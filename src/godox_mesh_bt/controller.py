"""High-level controller for Godox Bluetooth Mesh proxy commands.

Examples
--------
>>> import tempfile
>>> path = tempfile.NamedTemporaryFile(delete=True).name
>>> MeshState("00" * 16, "11" * 16, 1, 2, 10, 0).save(path)
>>> GodoxController("AA:BB", path).state.sequence_number
10
"""

from __future__ import annotations

import logging
import asyncio
from collections.abc import Callable
from pathlib import Path
from typing import Any

from godox_mesh_bt.client import ProxyClient
from godox_mesh_bt.crypto import (
    build_vendor_access_payload,
    decrypt_proxy_network_pdu,
    proxy_network_pdu_origin,
    k3,
    pack_proxy_config_pdu,
    pack_proxy_network_pdus,
)
from godox_mesh_bt.protocol import (
    RGB_TYPE_RGBW,
    RECORD_CURRENT,
    SUB_FAN,
    SUB_STATUS_BATTERY,
    SUB_STATUS_CCT,
    RECORD_LAST,
    SUB_STATUS_VERSION,
    BatteryPower,
    McuVersion,
    StatusResponse,
    build_battery_request,
    build_cct_command,
    build_color_chip_command,
    build_control_mode_command,
    build_mcu_version_request,
    build_motion_recognize_command,
    build_selfie_cct_command,
    build_smoothness_command,
    build_version_request,
    build_fx_command,
    build_fan_command,
    build_hsi_command,
    build_rgb_wide_command,
    build_rgbw_command,
    build_status_request,
    build_v2_command,
    build_xy_command,
    parse_battery_power_response,
    parse_mcu_version_response,
    parse_version_response,
    parse_status_response,
)
from godox_mesh_bt.state import MeshState

logger = logging.getLogger(__name__)

CONTROL_SETTLE_SECONDS = 0.25
BEACON_WAIT_TIMEOUT = 2.0
PROXY_CONFIG_ACK_TIMEOUT = 5.0


REQUEST_OPCODE = 135664
"""Vendor access opcode for commands sent to the light (0x0211F0)."""

RESPONSE_OPCODE = 135665
"""Vendor access opcode the light answers on (0x0211F1).

Commands go out on :data:`REQUEST_OPCODE` and are never acknowledged. Status,
version and battery requests are the exception: the Bluetooth chip answers them
on this opcode (RB-01). It is the only vendor opcode the vendor app registers
for replies, and everything it parses arrives on it: battery (``A6``), versions
and the OTA gate (``AF``), register replies (``AC``) and ``DF`` reports
(docs/apk/README.md, "Every reply the app parses").
"""

STATUS_TIMEOUT_SECONDS = 3.0


def _remover(listeners: list[Any], listener: Any) -> Callable[[], None]:
    """A callable that takes *listener* out of *listeners*, harmless if already gone."""

    def remove() -> None:
        if listener in listeners:
            listeners.remove(listener)

    return remove


class StatusTimeout(TimeoutError):
    """Raised when a light does not answer a status request in time."""


class BatteryTimeout(TimeoutError):
    """Raised when a light does not answer a battery request in time."""


class VersionTimeout(TimeoutError):
    """Raised when a light does not answer a version request in time."""


class GodoxController:
    """Control a provisioned Godox light through Bluetooth Mesh Proxy.

    Parameters
    ----------
    address
        Platform-specific BLE address or identifier for the light.
    state_path
        Path to ``mesh_state.json`` containing the 16-byte mesh keys as hex
        strings and the current sequence number.
    client_factory
        Optional Bleak-compatible client factory for tests or custom transports.
    state
        In-memory mesh state, used instead of reading ``state_path``.
    state_writer
        Called with the advanced state after every PDU. Supplying this replaces
        writing ``state_path``, which lets a long-running caller persist the
        sequence number somewhere other than a file.
    beacon_wait_timeout
        Seconds to wait for the Secure Network Beacon before giving up on the
        echo and continuing.
    proxy_config_ack_timeout
        Seconds to wait for each Proxy Filter Status acknowledgement. The
        device only sends these during the provisioning session, so a caller
        that reconnects often can set this low to avoid stalling on an
        acknowledgement that is not coming.

    Examples
    --------
    >>> import tempfile
    >>> path = tempfile.NamedTemporaryFile(delete=True).name
    >>> MeshState("00" * 16, "11" * 16, 1, 2, 10, 0).save(path)
    >>> GodoxController("AA:BB", path).address
    'AA:BB'
    """

    def __init__(
        self,
        address: str,
        state_path: str | Path | None = None,
        client_factory: Any = None,
        *,
        state: MeshState | None = None,
        state_writer: Callable[[MeshState], None] | None = None,
        beacon_wait_timeout: float = BEACON_WAIT_TIMEOUT,
        proxy_config_ack_timeout: float = PROXY_CONFIG_ACK_TIMEOUT,
    ) -> None:
        self.address = address
        self.beacon_wait_timeout = beacon_wait_timeout
        self.proxy_config_ack_timeout = proxy_config_ack_timeout
        self.state_path = Path(state_path) if state_path is not None else None
        if state is not None:
            self.state = state
        elif self.state_path is not None:
            self.state = MeshState.load(self.state_path)
        else:
            raise ValueError("GodoxController requires either state or state_path")
        self._state_writer = state_writer
        self._client = ProxyClient(address, client_factory=client_factory)
        self._client_factory = client_factory
        self._control_write_pending = False
        self._status: StatusResponse | None = None
        self._status_event = asyncio.Event()
        #: (node, records accepted) for the status request in flight. A reply
        #: that does not match is someone else's answer (RB-04, RB-07).
        self._status_wanted: tuple[int, frozenset[int] | None] | None = None
        #: Called with (source address, record) for every status reply that
        #: arrives, asked for or not -- the receiving half of a probe.
        self._status_listeners: list[Callable[[int, StatusResponse], None]] = []
        #: Called with the source address of every PDU a node sends that
        #: authenticates on this network -- including a segment of a long reply
        #: the library does not reassemble (RB-08). It says the node answered.
        self._heard_listeners: list[Callable[[int], None]] = []
        self._battery: BatteryPower | None = None
        self._battery_event = asyncio.Event()
        self._version: int | None = None
        self._version_event = asyncio.Event()
        self._mcu_version: McuVersion | None = None
        self._mcu_version_event = asyncio.Event()
        #: The node each battery or version request in flight was sent to. A
        #: reply from any other node is someone else's answer: record 03 can
        #: carry another light's A6 (RB-06), and replies share one opcode.
        self._reply_from: dict[str, int] = {}

    @property
    def is_connected(self) -> bool:
        """Return whether the Mesh Proxy connection is currently open.

        Returns
        -------
        bool
            ``True`` when the underlying proxy client reports a live connection.

        Examples
        --------
        >>> import tempfile
        >>> path = tempfile.NamedTemporaryFile(delete=True).name
        >>> MeshState("00" * 16, "11" * 16, 1, 2, 10, 0).save(path)
        >>> GodoxController("AA:BB", path).is_connected
        False
        """

        return self._client.is_connected

    async def __aenter__(self) -> GodoxController:
        """Connect and return the controller for async context manager use.

        Returns
        -------
        GodoxController
            Connected controller instance.

        Examples
        --------
        >>> GodoxController.__aenter__.__name__
        '__aenter__'
        """

        await self.connect()
        return self


    async def __aexit__(self, exc_type: object, exc: object, tb: object) -> None:
        """Disconnect when leaving an async context manager.

        Parameters
        ----------
        exc_type
            Exception type raised inside the context, if any.
        exc
            Exception value raised inside the context, if any.
        tb
            Traceback raised inside the context, if any.

        Returns
        -------
        None
            The BLE proxy connection is closed.
        """

        await self.disconnect()

    async def connect(self) -> None:
        """Connect to the Mesh Proxy and install a whitelist filter.

        Returns
        -------
        None
            The proxy client connects, starts notifications, echoes the beacon
            when available, and sends proxy filter configuration PDUs.

        Examples
        --------
        >>> GodoxController.connect.__name__
        'connect'
        """

        if self.is_connected:
            # Already set up: connecting again would subscribe a second time
            # and handle every PDU twice.
            return
        logger.debug("connecting controller to %s", self.address)
        await self._client.connect()
        logger.debug("controller connected")
        try:
            await self._set_up_proxy()
        except BaseException:
            # A half-set-up link is no use, and __aexit__ will not run.
            try:
                await self._client.disconnect()
            except Exception as err:  # noqa: BLE001 - report the original failure
                logger.debug("disconnect after a failed connect failed: %s", err)
            raise

    async def _set_up_proxy(self) -> None:
        """Subscribe, echo the beacon and install the proxy filter."""

        beacon_event: asyncio.Event = asyncio.Event()
        proxy_ack_event: asyncio.Event = asyncio.Event()
        pending_beacon: list[bytes] = []

        def on_proxy_notify(proxy_pdu: bytes) -> None:
            pdu = bytes(proxy_pdu)
            logger.debug("raw proxy notification (%d bytes): %s", len(pdu), pdu.hex() if pdu else "<empty>")
            if not pdu:
                return
            pdu_type = pdu[0]
            if pdu_type == 0x01:
                logger.debug("proxy beacon received (%d bytes): %s", len(pdu), pdu.hex())
                if len(pdu) >= 11:
                    beacon_network_id = pdu[3:11].hex()
                    our_network_id = k3(bytes.fromhex(self.state.network_key)).hex()
                    if beacon_network_id == our_network_id:
                        logger.debug("beacon network ID matches our key: %s ✓", beacon_network_id)
                        if len(pdu) >= 15:
                            beacon_iv_index = int.from_bytes(pdu[11:15], "big")
                            if beacon_iv_index != self.state.iv_index:
                                logger.warning(
                                    "the network's IV Index is 0x%08x, the mesh state's 0x%08x: "
                                    "commands will not be accepted until the state is updated",
                                    beacon_iv_index,
                                    self.state.iv_index,
                                )
                    else:
                        logger.warning(
                            "beacon network ID %s does not match our key (ours: %s) — wrong provisioning key!",
                            beacon_network_id,
                            our_network_id,
                        )
                pending_beacon.clear()
                pending_beacon.append(pdu)
                beacon_event.set()
            elif pdu_type == 0x02:
                logger.debug(
                    "proxy config ack received (%d bytes): %s", len(pdu), pdu.hex()
                )
                proxy_ack_event.set()
            else:
                logger.debug("proxy notification received (type=0x%02x): %s", pdu_type, pdu.hex())
                self._handle_response(pdu)

        await self._client.start_notify(on_proxy_notify)
        logger.debug("proxy notifications started")
        try:
            # Echo the Secure Network Beacon back to the device before proxy config.
            # This step is required by the Bluetooth Mesh proxy protocol: the proxy client
            # must echo the beacon to establish itself as a trusted bearer.
            try:
                await asyncio.wait_for(
                    beacon_event.wait(), timeout=self.beacon_wait_timeout
                )
                logger.debug("echoing beacon back to proxy Data In")
                await self._client.write_proxy(pending_beacon[0])
            except (TimeoutError, asyncio.TimeoutError):
                logger.warning("no beacon received from device; proceeding without beacon echo")

            net_key = bytes.fromhex(self.state.network_key)
            await self._send_proxy_config(
                opcode=0x00,
                parameters=bytes([0x00]),  # 0x00 = WHITELIST (0x01 = BLACKLIST, unsupported by Telink)
                net_key=net_key,
                proxy_notify=proxy_ack_event,
                label="filter type",
            )

            filter_addresses = self.state.provisioner_address.to_bytes(2, "big") + (0xFFFF).to_bytes(2, "big")
            await self._send_proxy_config(
                opcode=0x01,
                parameters=filter_addresses,
                net_key=net_key,
                proxy_notify=proxy_ack_event,
                label="whitelist",
            )
            logger.debug("proxy notifications left active for session")
        finally:
            logger.debug("proxy initialization complete")

    async def disconnect(self) -> None:
        """Disconnect from the Mesh Proxy.

        Returns
        -------
        None
            Notifications are stopped and the BLE connection is closed.

        Examples
        --------
        >>> GodoxController.disconnect.__name__
        'disconnect'
        """

        logger.debug("disconnecting controller for %s", self.address)
        if self._control_write_pending:
            logger.debug("waiting %.2fs for control write to settle", CONTROL_SETTLE_SECONDS)
            await asyncio.sleep(CONTROL_SETTLE_SECONDS)
            self._control_write_pending = False
        try:
            if self._client.is_connected:
                await self._client.stop_notify()
                logger.debug("proxy notifications stopped")
        except Exception as err:  # noqa: BLE001 - the link may already be gone
            logger.debug("stopping notifications failed: %s", err)
        finally:
            # Always release the underlying client, even after a dropped link.
            await self._client.disconnect()

    def _advance_state(self) -> None:
        self.state = self.state.next_sequence()
        if self._state_writer is not None:
            self._state_writer(self.state)
        elif self.state_path is not None:
            self.state.save(self.state_path)

    async def _send_proxy_config(
        self,
        *,
        opcode: int,
        parameters: bytes,
        net_key: bytes,
        proxy_notify: asyncio.Event,
        label: str,
    ) -> None:
        proxy_config = pack_proxy_config_pdu(
            opcode=opcode,
            parameters=parameters,
            net_key=net_key,
            iv_index=self.state.iv_index,
            seq=self.state.sequence_number,
            src=self.state.provisioner_address,
        )
        logger.debug("sending proxy config %s opcode=0x%02x", label, opcode)
        self._advance_state()
        await self._client.write_proxy(proxy_config)
        logger.debug("proxy config %s sent", label)
        try:
            await asyncio.wait_for(
                proxy_notify.wait(), timeout=self.proxy_config_ack_timeout
            )
        except (TimeoutError, asyncio.TimeoutError):
            logger.debug(
                "proxy config %s ack not received (normal — device may filter duplicate sequences)",
                label,
            )
        else:
            logger.debug("proxy config %s acknowledged", label)
            proxy_notify.clear()

    async def send_v2_command(
        self,
        model: int,
        end_byte: int,
        data: bytes,
        *,
        dst: int | None = None,
    ) -> None:
        """Send one Godox V2 vendor command through the Mesh Proxy.

        Parameters
        ----------
        model
            Godox V2 model or command family byte.
        end_byte
            V2 end byte placed before the checksum.
        data
            Exact command data bytes. V2 accepts at most five bytes; shorter
            values are padded with ``0xFF`` before transmission.
        dst
            Unicast address of the target node. Defaults to ``node_address``
            from the mesh state. One proxy connection can address every node on
            the network, so pass this to fan out across several lights.

        Returns
        -------
        None
            The packed proxy PDU is written and the sequence number is advanced.

        Examples
        --------
        >>> GodoxController.send_v2_command.__name__
        'send_v2_command'
        """

        logger.debug(
            "sending V2 command model=0x%02x end=0x%02x", model, end_byte
        )
        await self.send_payload(build_v2_command(model, end_byte, data), dst=dst)

    async def send_payload(self, payload: bytes, *, dst: int | None = None) -> None:
        """Send one already-framed Godox payload through the Mesh Proxy.

        Both frame formats ride the same vendor opcode, so everything above the
        framing -- encryption, addressing, the sequence counter -- is shared.
        V2 frames are always eight bytes; V3 frames carry their own length and
        are used by the colour and parameterised-effect commands.

        Parameters
        ----------
        payload
            A complete Godox frame, checksum included.
        dst
            Unicast address of the target node. Defaults to ``node_address``
            from the mesh state. One proxy connection can address every node on
            the network, so pass this to fan out across several lights.

        Returns
        -------
        None
            The packed proxy PDU is written and the sequence number is advanced.

        Examples
        --------
        >>> GodoxController.send_payload.__name__
        'send_payload'
        """

        destination = self.state.node_address if dst is None else dst
        if not 0x0001 <= destination <= 0xFFFF:
            raise ValueError(f"destination must be a mesh address 0x0001-0xFFFF, got {destination}")
        logger.debug(
            "sending godox payload dst=0x%04x payload=%s",
            destination,
            payload.hex(),
        )
        access_payload = build_vendor_access_payload(REQUEST_OPCODE, payload)
        net_key = bytes.fromhex(self.state.network_key)
        app_key = bytes.fromhex(self.state.app_key)
        # A frame longer than one PDU holds is segmented, each segment with a
        # sequence number of its own; short frames go out as one PDU.
        proxy_pdus = pack_proxy_network_pdus(
            access_payload,
            net_key,
            app_key,
            iv_index=self.state.iv_index,
            seq=self.state.sequence_number,
            src=self.state.provisioner_address,
            dst=destination,
            ttl=10,
        )
        for proxy_pdu in proxy_pdus:
            # Saved before the PDU is on air, so a crash in between cannot
            # reuse the sequence number.
            self._advance_state()
            await self._client.write_proxy(proxy_pdu)
            logger.debug("sent proxy PDU %s", proxy_pdu.hex())
        logger.debug("vendor command sent in %d PDU(s)", len(proxy_pdus))
        self._control_write_pending = True

    # derives-from: PW-01 @ba7b210589
    async def power_on(self, *, dst: int | None = None) -> None:
        """Send the Godox power-on command, ``FE 00`` (PW-01), once.

        The vendor app sends it twice; this sends it once, and a caller that
        wants the repeat sends it again.

        Parameters
        ----------
        dst
            Unicast address of the target node. Defaults to ``node_address``
            from the mesh state.

        Returns
        -------
        None
            The command is sent through :meth:`send_v2_command`.

        Examples
        --------
        >>> GodoxController.power_on.__name__
        'power_on'
        """

        logger.debug("power on requested for %s dst=%s", self.address, dst)
        await self.send_v2_command(0xFE, 0xFF, bytes([0x00]), dst=dst)

    # derives-from: PW-01 @ba7b210589
    async def power_off(self, *, dst: int | None = None) -> None:
        """Send the Godox power-off command, ``FE 01`` (PW-01), once.

        The vendor app sends it twice; this sends it once, and a caller that
        wants the repeat sends it again.

        Parameters
        ----------
        dst
            Unicast address of the target node. Defaults to ``node_address``
            from the mesh state.

        Returns
        -------
        None
            The command is sent through :meth:`send_v2_command`.

        Examples
        --------
        >>> GodoxController.power_off.__name__
        'power_off'
        """

        logger.debug("power off requested for %s dst=%s", self.address, dst)
        await self.send_v2_command(0xFE, 0xFF, bytes([0x01]), dst=dst)

    # derives-from: ST-11 @1486b88e70
    async def set_params(
        self,
        *,
        brightness: float | None = None,
        cct: int | None = None,
        dst: int | None = None,
        min_kelvin: int | None = None,
        max_kelvin: int | None = None,
        gm: int = 0,
        supports_gm: bool = False,
        circle: int = 0,
    ) -> None:
        """Set brightness and color temperature in a single V2 command.

        Parameters
        ----------
        brightness
            Brightness percentage from 0 through 100. Decimal tenths are encoded
            in the V2 end byte. One frame carries both values, so when this is
            ``None`` (and *cct* is given) 100 % is sent.
        cct
            Correlated color temperature in Kelvin, bounded by *min_kelvin* and
            *max_kelvin* when the caller knows the model's range. When this is
            ``None`` (and *brightness* is given) 5600 K is sent.
        dst
            Unicast address of the target node. Defaults to ``node_address``
            from the mesh state.
        min_kelvin, max_kelvin
            The model's colour-temperature range, when the caller knows it;
            otherwise *cct* is bounded only by what the frame can carry.
        gm
            Green/magenta tint. Only models with a tint range honour it.
        supports_gm
            Whether this model has a tint range, which selects how the value is
            encoded. See :func:`godox_mesh_bt.protocol.build_cct_command`.
        circle
            The dimming curve in frame byte 4 (ST-11). 0, linear, by default,
            as the vendor app sends until a curve is picked; ``0xFF`` names no
            curve, which most lights ignore, keeping their own.

        Returns
        -------
        None
            A single vendor command is sent when at least one of *brightness*
            and *cct* is given; nothing is sent when neither is.

        Examples
        --------
        >>> GodoxController.set_params.__name__
        'set_params'
        """
        logger.debug("set params requested: brightness=%s cct=%s dst=%s", brightness, cct, dst)

        # If neither is provided, do nothing
        if brightness is None and cct is None:
            return

        # Default values if one is missing (CCT 5600K, Brightness 100%)
        final_brightness = brightness if brightness is not None else 100.0
        final_cct = cct if cct is not None else 5600

        # Bound by the model's own range when the caller knows it; otherwise by
        # what the protocol can encode. Hardcoding one light's 2800-6500 K here
        # rejected valid commands for half the Godox mesh range.
        cct_bounds: dict[str, int] = {}
        if min_kelvin is not None:
            cct_bounds["min_kelvin"] = min_kelvin
        if max_kelvin is not None:
            cct_bounds["max_kelvin"] = max_kelvin

        await self.send_payload(
            build_cct_command(
                final_brightness,
                final_cct,
                gm=gm,
                supports_gm=supports_gm,
                circle=circle,
                **cct_bounds,
            ),
            dst=dst,
        )

    # derives-from: RB-04 @bc82b7060c
    # derives-from: RB-07 @b15d1f8eda
    # derives-from: RB-08 @7594f0b884
    # derives-from: TR-02 @cd25b95d1e
    def _handle_response(self, proxy_pdu: bytes) -> None:
        """Decode a proxy notification and record any status reply it carries.

        Parameters
        ----------
        proxy_pdu
            Raw bytes from the Mesh Proxy Data Out characteristic.

        Returns
        -------
        None
            Anything that is not a decryptable status reply is ignored: the
            same characteristic carries beacons, proxy configuration
            acknowledgements and traffic for other nodes.

        Examples
        --------
        >>> GodoxController._handle_response.__name__
        '_handle_response'
        """

        if not proxy_pdu or (proxy_pdu[0] & 0x3F) != 0x00:
            return
        origin = proxy_network_pdu_origin(
            proxy_pdu, bytes.fromhex(self.state.network_key), iv_index=self.state.iv_index
        )
        if origin is not None:
            for heard in list(self._heard_listeners):
                try:
                    heard(origin[0])
                except Exception:  # noqa: BLE001 - a listener's bug must not lose the reply
                    logger.exception("heard listener %r failed", heard)
        try:
            decrypted = decrypt_proxy_network_pdu(
                proxy_pdu,
                bytes.fromhex(self.state.network_key),
                bytes.fromhex(self.state.app_key),
                iv_index=self.state.iv_index,
            )
        except Exception as err:  # noqa: BLE001 - notifications are untrusted input
            logger.debug("inbound PDU did not decrypt: %s", err)
            return

        payload = decrypted.access_payload
        if len(payload) < 4:
            return
        opcode = int.from_bytes(payload[:3], "little")
        if opcode != RESPONSE_OPCODE:
            logger.debug("inbound vendor opcode 0x%06x is not a status reply", opcode)
            return

        v2 = payload[3:]
        if v2 and SUB_STATUS_CCT <= v2[0] <= RECORD_LAST and self._status_listeners:
            try:
                record = parse_status_response(v2)
            except ValueError as err:
                logger.debug("status record did not parse: %s", err)
            else:
                for listener in list(self._status_listeners):
                    try:
                        listener(decrypted.src, record)
                    except Exception:  # noqa: BLE001 - a listener's bug must not lose the reply
                        logger.exception("status listener %r failed", listener)
        wanted = self._status_wanted
        if (
            wanted is not None
            and wanted[1] is None
            and decrypted.src == wanted[0]
            and v2
            and SUB_STATUS_CCT <= v2[0] <= RECORD_LAST
        ):
            # A current-mode request takes whatever record the MCU wrote last,
            # battery (A6) included, before the battery path can claim it.
            try:
                self._status = parse_status_response(v2)
            except ValueError as err:
                logger.debug("current-mode reply did not parse: %s", err)
                return
            self._status_event.set()
            return
        if len(v2) >= 2 and v2[0] == SUB_STATUS_VERSION and v2[1] == 0x30:
            if decrypted.src != self._reply_from.get("mcu_version"):
                logger.debug("MCU version reply from 0x%04x answers no request to it", decrypted.src)
                return
            try:
                mcu_version = parse_mcu_version_response(v2)
            except ValueError as err:
                logger.debug("MCU version reply did not parse: %s", err)
                return
            logger.debug("MCU version from 0x%04x: %s", decrypted.src, mcu_version)
            self._mcu_version = mcu_version
            self._mcu_version_event.set()
            return
        if len(v2) >= 2 and v2[0] == SUB_STATUS_VERSION and v2[1] == 0x20:
            if decrypted.src != self._reply_from.get("version"):
                logger.debug("version reply from 0x%04x answers no request to it", decrypted.src)
                return
            try:
                version = parse_version_response(v2)
            except ValueError as err:
                logger.debug("version reply did not parse: %s", err)
                return
            logger.debug("version from 0x%04x: %d", decrypted.src, version)
            self._version = version
            self._version_event.set()
            return
        if (
            v2
            and v2[0] == SUB_STATUS_BATTERY
            and wanted is not None
            and wanted[1] is not None
            and SUB_STATUS_BATTERY in wanted[1]
            and decrypted.src == wanted[0]
            and "battery" not in self._reply_from
        ):
            # request_status(record=0xA6) asked for the record itself.
            pass
        elif v2 and v2[0] == SUB_STATUS_BATTERY:
            if decrypted.src != self._reply_from.get("battery"):
                logger.debug("battery reply from 0x%04x answers no request to it", decrypted.src)
                return
            try:
                battery = parse_battery_power_response(v2)
            except ValueError as err:
                logger.debug("battery reply did not parse: %s", err)
                return
            logger.debug(
                "battery from 0x%04x: %d%% state=%d",
                decrypted.src,
                battery.power_percent,
                battery.state,
            )
            self._battery = battery
            self._battery_event.set()
            return

        try:
            status = parse_status_response(v2)
        except ValueError as err:
            logger.debug("status reply did not parse: %s", err)
            return

        logger.debug(
            "status from 0x%04x: brightness=%s cct=%s effect=%s",
            decrypted.src,
            status.brightness,
            status.cct,
            status.effect,
        )
        wanted = self._status_wanted
        if wanted is None:
            logger.debug("unrequested status reply ignored")
            return
        node, records = wanted
        if decrypted.src != node or records is None or status.sub_command not in records:
            # A late reply to an earlier request, or another light's answer:
            # returning it here would put the wrong state on this light.
            logger.debug(
                "status 0x%02x from 0x%04x is not the answer to the request for "
                "0x%04x; ignored", status.sub_command, decrypted.src, node,
            )
            return
        self._status = status
        self._status_event.set()

    def add_heard_listener(self, listener: Callable[[int], None]) -> Callable[[], None]:
        """Call *listener* with the source of every PDU a node sends on this network; returns a remover.

        Segments of a long reply included, which the status listeners never
        see because they are not reassembled (RB-08). A listener that raises
        is logged and skipped. The remover may be called more than once.
        """
        self._heard_listeners.append(listener)
        return _remover(self._heard_listeners, listener)

    def add_status_listener(
        self, listener: Callable[[int, StatusResponse], None]
    ) -> Callable[[], None]:
        """Call ``listener(src, record)`` for every status reply; returns a remover.

        The receiving half of :meth:`send_status_probe`. Every reply is passed on,
        whoever it answers: deciding which to trust is the caller's business.
        A listener that raises is logged and skipped. The remover may be called
        more than once.

        Examples
        --------
        >>> GodoxController.add_status_listener.__name__
        'add_status_listener'
        """
        self._status_listeners.append(listener)
        return _remover(self._status_listeners, listener)

    # derives-from: RB-01 @7146695752
    async def send_status_probe(self, *, dst: int | None = None, record: int = SUB_STATUS_CCT) -> None:
        """Send a status request and return at once, without waiting for a reply.

        Polling as a lossy probe: the reply, if one comes, reaches the listeners
        added with :meth:`add_status_listener`; none may come at all. The
        Bluetooth chip answers from RAM, never the MCU (RB-01), so a probe
        cannot disturb the light and is answered whether it is on or off.

        Examples
        --------
        >>> GodoxController.send_status_probe.__name__
        'send_status_probe'
        """
        await self.send_v2_command_raw(build_status_request(record=record), dst=dst)

    # derives-from: RB-01 @7146695752
    # derives-from: RB-05 @e43ecad1bf
    # derives-from: RB-06 @36eb9aecaa
    # derives-from: RB-14 @275a13c9ae
    # derives-from: RB-15 @04e611381f
    # derives-from: RB-04 @bc82b7060c
    # derives-from: RB-07 @b15d1f8eda
    async def request_status(
        self,
        *,
        dst: int | None = None,
        record: int = SUB_STATUS_CCT,
        timeout: float = STATUS_TIMEOUT_SECONDS,
    ) -> StatusResponse:
        """Ask a light to report its state and wait for the reply.

        Parameters
        ----------
        dst
            Unicast address of the node to query. Defaults to ``node_address``.
        record
            Which record to ask for (RB-05): :data:`SUB_STATUS_CCT` (the
            default), :data:`SUB_STATUS_EFFECT`, the battery record ``0xA6``,
            or :data:`RECORD_CURRENT` for the MCU's most recent frame -- the
            current mode (RB-06). One request of each kind (status, battery,
            version, MCU version) may be in flight at a time: each has one
            reply slot, so callers serialise them, as Home Assistant does.
        timeout
            Seconds to wait for the reply.

        Returns
        -------
        StatusResponse
            The record, from the node asked. Only a reply from that node,
            carrying that record, is accepted; for :data:`RECORD_CURRENT`
            any record is, since it is whichever the MCU wrote last.

        Raises
        ------
        StatusTimeout
            If no matching reply arrives. The Bluetooth chip answers from RAM
            whether the light is on or off (RB-01), so a timeout means the node
            was not reached -- or, briefly, that it was busy resending a long
            reply (RB-14).

        Examples
        --------
        >>> GodoxController.request_status.__name__
        'request_status'
        """

        # Clear first so a reply that arrived earlier cannot be mistaken for
        # the answer to this request.
        self._status = None
        self._status_event.clear()
        # For the current mode, any record: it is whichever the MCU wrote last
        # (RB-06) -- a gel echo (RB-15), or a battery update, as well as a mode.
        accepted = None if record == RECORD_CURRENT else frozenset({record})
        self._status_wanted = (dst if dst is not None else self.state.node_address, accepted)
        try:
            await self.send_v2_command_raw(build_status_request(record=record), dst=dst)
            await asyncio.wait_for(self._status_event.wait(), timeout=timeout)
        except (TimeoutError, asyncio.TimeoutError) as err:
            raise StatusTimeout(
                f"{self.address} did not answer a status request within {timeout}s"
            ) from err
        finally:
            self._status_wanted = None

        assert self._status is not None
        return self._status

    # derives-from: RB-01 @7146695752
    # derives-from: RB-05 @e43ecad1bf
    # derives-from: RB-06 @36eb9aecaa
    # derives-from: docs/firmware/bt-chip.md#41-fd-01-record-read-0x2fbe @fa041b3fb6
    # derives-from: docs/live/sl60iibi.md#the-records @eb24704de8
    async def request_battery(
        self,
        *,
        dst: int | None = None,
        timeout: float = STATUS_TIMEOUT_SECONDS,
    ) -> BatteryPower:
        """Ask a battery-powered light to report its charge and wait for the reply.

        The request selects record ``A6`` by its end byte (RB-05), and the
        Bluetooth chip answers from its copy in RAM (RB-01).

        Parameters
        ----------
        dst
            Unicast address of the node to query. Defaults to ``node_address``.
        timeout
            Seconds to wait for the reply.

        Returns
        -------
        BatteryPower
            The reported charge percentage, remaining runtime, and charge state.

        Raises
        ------
        BatteryTimeout
            If no reply arrives. A light without a battery answers too, with
            the Bluetooth chip's boot record: a constant 100 %.

        Examples
        --------
        >>> GodoxController.request_battery.__name__
        'request_battery'
        """

        self._battery = None
        self._battery_event.clear()
        self._reply_from["battery"] = dst if dst is not None else self.state.node_address

        await self.send_v2_command_raw(build_battery_request(), dst=dst)
        try:
            await asyncio.wait_for(self._battery_event.wait(), timeout=timeout)
        except (TimeoutError, asyncio.TimeoutError) as err:
            raise BatteryTimeout(
                f"{self.address} did not answer a battery request within {timeout}s"
            ) from err
        finally:
            # A reply after this is late: it must not answer the next request.
            self._reply_from.pop("battery", None)

        assert self._battery is not None
        return self._battery

    # derives-from: RB-01 @7146695752
    # derives-from: VR-02 @5250beb4f3
    # derives-from: docs/apk/commands.md#af-30-product-and-mcu-version @fa0aacba45
    async def request_mcu_version(
        self,
        *,
        dst: int | None = None,
        timeout: float = STATUS_TIMEOUT_SECONDS,
    ) -> McuVersion:
        """Ask a light for its MCU version block and wait for the reply.

        Answered by the Bluetooth chip from a block the MCU overwrites (VR-02,
        read on the LK8620 and LK8720 images), so the MCU need not answer; a
        block the MCU never filled reports unset, and so do the tested lights
        and SL RF lights, whose block says nothing about the MCU's version.

        Parameters
        ----------
        dst
            Unicast address of the node to query. Defaults to ``node_address``.
        timeout
            Seconds to wait for the reply.

        Returns
        -------
        McuVersion
            The block, read the way the vendor app shows it (the app's `AF 30` parse).

        Raises
        ------
        VersionTimeout
            If no reply arrives.

        Examples
        --------
        >>> GodoxController.request_mcu_version.__name__
        'request_mcu_version'
        """

        self._mcu_version = None
        self._mcu_version_event.clear()
        self._reply_from["mcu_version"] = dst if dst is not None else self.state.node_address

        await self.send_v2_command_raw(build_mcu_version_request(), dst=dst)
        try:
            await asyncio.wait_for(self._mcu_version_event.wait(), timeout=timeout)
        except (TimeoutError, asyncio.TimeoutError) as err:
            raise VersionTimeout(
                f"no MCU version reply from 0x{dst or self.state.node_address:04x}"
            ) from err
        finally:
            # A reply after this is late: it must not answer the next request.
            self._reply_from.pop("mcu_version", None)
        assert self._mcu_version is not None
        return self._mcu_version

    # derives-from: RB-01 @7146695752
    # derives-from: VR-01 @9eb521c451
    # derives-from: docs/firmware/flashing/README.md#what-the-patch-changes @d7a0907cb6
    async def request_version(
        self,
        *,
        dst: int | None = None,
        timeout: float = STATUS_TIMEOUT_SECONDS,
    ) -> int:
        """Ask a light for its BLE firmware version and wait for the reply.

        Answered locally by the BLE chip, never the MCU (RB-01), from a value
        compiled into the image (VR-01), so it is reliable on stock firmware too. The readback patch makes a light report version 1,
        which is how the patch is detected.

        Parameters
        ----------
        dst
            Unicast address of the node to query. Defaults to ``node_address``.
        timeout
            Seconds to wait for the reply.

        Returns
        -------
        int
            The reported version, one byte (stock ``0x66`` = 102 on LK8620 and LK8720,
            ``0x67`` on LK8728B (VR-01); 1 patched).

        Raises
        ------
        VersionTimeout
            If no reply arrives.

        Examples
        --------
        >>> GodoxController.request_version.__name__
        'request_version'
        """

        self._version = None
        self._version_event.clear()
        self._reply_from["version"] = dst if dst is not None else self.state.node_address

        await self.send_v2_command_raw(build_version_request(), dst=dst)
        try:
            await asyncio.wait_for(self._version_event.wait(), timeout=timeout)
        except (TimeoutError, asyncio.TimeoutError) as err:
            raise VersionTimeout(
                f"{self.address} did not answer a version request within {timeout}s"
            ) from err
        finally:
            # A reply after this is late: it must not answer the next request.
            self._reply_from.pop("version", None)

        assert self._version is not None
        return self._version

    async def set_hsi(
        self,
        *,
        hue: int,
        saturation: int,
        brightness: float,
        dst: int | None = None,
    ) -> None:
        """Set hue, saturation and intensity.

        The light leaves colour-temperature mode; a later
        :meth:`set_params` brings it back.

        Parameters
        ----------
        hue
            Hue in degrees, 0 through 360.
        saturation
            Saturation percentage, 0 through 100.
        brightness
            Brightness percentage, 0 through 100.
        dst
            Unicast address of the target node.

        Returns
        -------
        None
            One vendor command is sent.

        Examples
        --------
        >>> GodoxController.set_hsi.__name__
        'set_hsi'
        """

        logger.debug(
            "set hsi requested: hue=%s sat=%s brightness=%s dst=%s",
            hue,
            saturation,
            brightness,
            dst,
        )
        await self.send_payload(
            build_hsi_command(brightness, hue, saturation), dst=dst
        )

    async def set_rgbw(
        self,
        *,
        red: int,
        green: int,
        blue: int,
        white: int = 0,
        brightness: float,
        wide: bool = False,
        rgb_type: int = RGB_TYPE_RGBW,
        extra: tuple[int, int, int] | None = None,
        dst: int | None = None,
    ) -> None:
        """Set the light's colour channels directly.

        Two wire formats exist and a model accepts only one of them, decided by
        its catalogue ``rgbDisplay``: 0 takes single bytes, 1 and 2 take
        sixteen-bit values scaled to 0-1000. Pass *wide* for the latter and
        scale the channel values to match.

        Parameters
        ----------
        red, green, blue, white
            Channel values. 0-255 normally; 0-1000 when *wide* is set, where
            *white* is ignored in favour of *extra*.
        brightness
            Brightness percentage, 0 through 100.
        wide
            Send the sixteen-bit V3 frame instead of the byte-per-channel one.
        rgb_type
            Which extra channels the wide frame carries. Ignored unless *wide*.
        extra
            The three trailing channels of the wide frame, defaulting to zero.
        dst
            Unicast address of the target node.

        Returns
        -------
        None
            One vendor command is sent.

        Examples
        --------
        >>> GodoxController.set_rgbw.__name__
        'set_rgbw'
        """

        logger.debug(
            "set rgb requested: r=%s g=%s b=%s w=%s wide=%s dst=%s",
            red,
            green,
            blue,
            white,
            wide,
            dst,
        )
        if wide:
            payload = build_rgb_wide_command(
                brightness,
                red,
                green,
                blue,
                rgb_type=rgb_type,
                extra=extra or (0, 0, 0),
            )
        else:
            payload = build_rgbw_command(brightness, red, green, blue, white)
        await self.send_payload(payload, dst=dst)

    async def set_xy(
        self,
        *,
        x: float,
        y: float,
        brightness: float,
        color_gamut: int | None = None,
        dst: int | None = None,
    ) -> None:
        """Set CIE 1931 xy chromaticity.

        Parameters
        ----------
        x, y
            Chromaticity coordinates, 0 through 1.
        brightness
            Brightness percentage, 0 through 100.
        color_gamut
            Optional gamut selector; omitted from the frame when ``None``.
        dst
            Unicast address of the target node.

        Returns
        -------
        None
            One vendor command is sent.

        Examples
        --------
        >>> GodoxController.set_xy.__name__
        'set_xy'
        """

        logger.debug("set xy requested: x=%s y=%s dst=%s", x, y, dst)
        await self.send_payload(
            build_xy_command(brightness, x, y, color_gamut=color_gamut), dst=dst
        )

    async def set_color_chip(
        self,
        *,
        brand: int,
        number: int,
        brightness: float,
        version: int = 2,
        sub_brand: int = 0,
        temp_mode: int = 0,
        dst: int | None = None,
    ) -> None:
        """Make the light emulate a lighting gel.

        Parameters
        ----------
        brand, number, sub_brand
            Which gel, as the wire names it. See
            :func:`godox_mesh_bt.protocol.build_color_chip_command`.
        brightness
            Brightness percentage, 0 through 100.
        version
            The model's ``colorChipVersion``, which selects the frame.
        temp_mode
            Colour-temperature base the gel is applied over.
        dst
            Unicast address of the target node.

        Returns
        -------
        None
            One vendor command is sent.

        Examples
        --------
        >>> GodoxController.set_color_chip.__name__
        'set_color_chip'
        """

        logger.debug(
            "colour chip requested: brand=%s number=%s version=%s dst=%s",
            brand,
            number,
            version,
            dst,
        )
        await self.send_payload(
            build_color_chip_command(
                brightness,
                brand=brand,
                number=number,
                version=version,
                sub_brand=sub_brand,
                temp_mode=temp_mode,
            ),
            dst=dst,
        )

    async def set_control_mode(
        self, mode: int, frequency: int = 0, *, dst: int | None = None
    ) -> None:
        """Set the output profile and mains frequency.

        Both travel in one frame, which is why the catalogue lists the same
        models under ``controlMode`` and ``frequency``.

        Examples
        --------
        >>> GodoxController.set_control_mode.__name__
        'set_control_mode'
        """

        logger.debug("control mode %s frequency %s dst=%s", mode, frequency, dst)
        await self.send_payload(
            build_control_mode_command(mode, frequency), dst=dst
        )

    async def set_smoothness(self, mode: int, *, dst: int | None = None) -> None:
        """Set how the light ramps between levels.

        Examples
        --------
        >>> GodoxController.set_smoothness.__name__
        'set_smoothness'
        """

        logger.debug("smoothness %s dst=%s", mode, dst)
        await self.send_payload(build_smoothness_command(mode), dst=dst)

    async def set_motion_recognize(
        self, enabled: bool, *, dst: int | None = None
    ) -> None:
        """Enable or disable recognition of an attached motorised accessory.

        Examples
        --------
        >>> GodoxController.set_motion_recognize.__name__
        'set_motion_recognize'
        """

        logger.debug("motion recognition %s dst=%s", enabled, dst)
        await self.send_payload(
            build_motion_recognize_command(enabled), dst=dst
        )

    async def set_selfie_cct(
        self, *, brightness: float, kelvin: int, dst: int | None = None
    ) -> None:
        """Set the selfie colour-temperature mode, on the models that have one.

        Examples
        --------
        >>> GodoxController.set_selfie_cct.__name__
        'set_selfie_cct'
        """

        logger.debug("selfie cct %sK at %s%% dst=%s", kelvin, brightness, dst)
        await self.send_payload(
            build_selfie_cct_command(brightness, kelvin), dst=dst
        )

    async def set_effect(
        self,
        effect: int,
        *,
        brightness: float,
        speed: int | None = None,
        effect_version: int = 0,
        dst: int | None = None,
        **params: int,
    ) -> None:
        """Run a lighting effect.

        Parameters
        ----------
        effect
            Effect symbol. Which symbols a light accepts is model-specific;
            see ``godox_mesh_bt.protocol.EFFECT_IDS`` for the fallback set.
        brightness
            Brightness percentage from 0 through 100.
        speed
            Effect speed; 0 is always valid. ``None`` sends 0 on the older
            frame and, on the newer, the vendor app's starting speed for that
            effect (see :func:`godox_mesh_bt.protocol.fx_v3_defaults`).
        effect_version
            The model's catalogue ``effectVersion``. This selects the frame:
            0 is the eight-byte ``0xF3`` command, 1 the V3 ``0xF7`` one. They
            are not interchangeable -- see
            :func:`godox_mesh_bt.protocol.build_fx_command`.
        dst
            Unicast address of the target node.
        **params
            Further per-effect parameters, for ``effect_version`` 1 only.

        Returns
        -------
        None
            One vendor command is sent.

        Examples
        --------
        >>> GodoxController.set_effect.__name__
        'set_effect'
        """

        logger.debug(
            "effect %s requested at brightness %s speed %s (version %s)",
            effect,
            brightness,
            speed,
            effect_version,
        )
        await self.send_payload(
            build_fx_command(
                effect,
                brightness,
                speed=speed,
                effect_version=effect_version,
                **params,
            ),
            dst=dst,
        )

    async def set_fan_mode(self, mode: int, *, dst: int | None = None) -> None:
        """Set the fan or cooling mode.

        Parameters
        ----------
        mode
            One of ``godox_mesh_bt.protocol.FAN_MODES``.
        dst
            Unicast address of the target node.

        Returns
        -------
        None
            The command is sent through :meth:`send_v2_command`.

        Examples
        --------
        >>> GodoxController.set_fan_mode.__name__
        'set_fan_mode'
        """

        frame = build_fan_command(mode)
        logger.debug("fan mode %s requested", mode)
        await self.send_v2_command(SUB_FAN, frame[6], frame[1:6], dst=dst)

    async def send_v2_command_raw(self, frame: bytes, *, dst: int | None = None) -> None:
        """Send an already-built eight-byte V2 frame.

        Parameters
        ----------
        frame
            Complete V2 frame including its checksum.
        dst
            Unicast address of the target node.

        Returns
        -------
        None
            The frame is written unchanged, so a caller can send a command this
            module does not model.

        Examples
        --------
        >>> GodoxController.send_v2_command_raw.__name__
        'send_v2_command_raw'
        """

        if len(frame) != 8:
            raise ValueError("V2 frame must be exactly 8 bytes")
        await self.send_v2_command(frame[0], frame[6], frame[1:6], dst=dst)

    async def rebind(self) -> None:
        """Re-send Config AppKey Add and Model App Bind, using the device key.

        For a light whose application key is gone (after a factory reset and
        re-provisioning). Uses the ``device_key``, keys and addresses from the
        controller's mesh state, and saves the advanced sequence number as the
        controller does after every PDU.

        It opens a Bluetooth connection of its own
        (:class:`~godox_mesh_bt.config_session.ConfigSession`), so call it while
        this controller is **not** connected: a held proxy link stops the light
        advertising, and the second connection would fail.

        Raises
        ------
        ValueError
            If the mesh state has no ``device_key``.
        RuntimeError
            If this controller is connected.
        godox_mesh_bt.config_session.ConfigFailed
            If the light rejects either message.

        Examples
        --------
        >>> GodoxController.rebind.__name__
        'rebind'
        """
        from .config_session import ConfigSession
        if self.is_connected:
            raise RuntimeError("disconnect before rebind(): it opens its own connection")
        if not self.state.device_key:
            raise ValueError(
                "device_key is not set in mesh state — rebind requires the device key. "
                "Ensure your mesh_state.json contains a device_key field."
            )
        session = ConfigSession(
            address=self.address,
            state=self.state,
            client_factory=self._client_factory,
        )
        self.state = await session.run()
        if self._state_writer is not None:
            self._state_writer(self.state)
        elif self.state_path is not None:
            self.state.save(self.state_path)
        logger.debug("rebind complete")
