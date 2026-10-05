"""Post-provisioning configuration session using Config Server model (device key path).

After a device is provisioned its App Key slot is empty.  This module sends
two Config Server messages over the Mesh Proxy connection to bind the app key:

1. **Config AppKey Add** (opcode ``0x00``) — installs the application key.
2. **Config Model App Bind** (opcode ``0x803D``) — binds the key to the
   Telink vendor model (CompanyID ``0x0211``, ModelID ``0x0000``).

Both messages are encrypted with the **device key** (unicast, TTL 10,
dst=``node_address``). AppKey Add is 20 bytes of access payload, too long for
one network PDU, so it goes out segmented (two segments).  The device must already be on the Mesh Proxy Service
(UUID ``0x1828``) advertising its network ID beacon before calling
:meth:`ConfigSession.run`.

Data path
---------
::

    Provisioner                         Device
    -----------                         ------
    Config AppKey Add (access PDU) →
                                 ←      Config AppKey Status
    Config Model App Bind         →
                                 ←      Config Model App Status

A status that reports a failure raises :class:`ConfigFailed`. A status that
does not arrive is not an error: the proxy's filter is never set up here, so
it may pass nothing back, and the session goes on after a short wait.

Examples
--------
>>> PROXY_DATA_IN_UUID
'00002add-0000-1000-8000-00805f9b34fb'
>>> PROXY_DATA_OUT_UUID
'00002ade-0000-1000-8000-00805f9b34fb'
"""
from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from typing import Any

from bleak import BleakClient

from .config import (
    TELINK_COMPANY_ID,
    TELINK_VENDOR_MODEL_ID,
    build_config_app_key_add,
    build_config_model_app_bind,
)
from .crypto import (
    decrypt_device_key_pdu,
    decrypt_network_pdu,
    deobfuscate,
    k2,
    pack_proxy_device_key_pdus,
)
from .state import MeshState

logger = logging.getLogger(__name__)

PROXY_DATA_IN_UUID = "00002add-0000-1000-8000-00805f9b34fb"
PROXY_DATA_OUT_UUID = "00002ade-0000-1000-8000-00805f9b34fb"

#: Seconds to wait for each Config status before going on without it.
STATUS_TIMEOUT = 1.0
#: Config AppKey Status and Config Model App Status opcodes.
APP_KEY_STATUS = bytes.fromhex("8003")
MODEL_APP_STATUS = bytes.fromhex("803e")


class ConfigFailed(Exception):
    """The node answered a Config message with a failure status."""


class ConfigSession:
    """Sends Config AppKey Add and Config Model App Bind to a freshly provisioned device.

    Uses the device key (Config Server path) over the mesh proxy connection.

    Parameters
    ----------
    address : str
        BLE device address of the provisioned node, now advertising the
        Mesh Proxy Service (UUID ``0x1828``).
    state : MeshState
        Mesh state containing ``network_key``, ``app_key``, ``device_key``,
        ``provisioner_address``, ``node_address``, and ``sequence_number``.
        ``device_key`` must be non-empty (set by :class:`ProvisioningSession`).

    Examples
    --------
    >>> from godox_mesh_bt.state import MeshState
    >>> state = MeshState("00"*16, "11"*16, 1, 2, 1, 0, device_key="aa"*16)
    >>> session = ConfigSession("AA:BB:CC:DD:EE:FF", state)
    >>> session._state.node_address
    2
    """

    def __init__(
        self,
        address: str,
        state: MeshState,
        *,
        client_factory: Callable[[str], Any] | None = None,
    ) -> None:
        self.address = address
        self._state = state
        self._client_factory = client_factory or BleakClient
        #: Status code per Config status opcode, as the node answered.
        self._statuses: dict[bytes, int] = {}
        self._status_event = asyncio.Event()

    @property
    def final_state(self) -> MeshState:
        """Return the mesh state with the sequence numbers this session used.

        Returns
        -------
        MeshState
            State advanced past every PDU the session sent. Persist this so the
            next session does not reuse a sequence number the device has already
            recorded in its replay protection list.

        Examples
        --------
        >>> from godox_mesh_bt.state import MeshState
        >>> state = MeshState("00"*16, "11"*16, 1, 2, 1, 0, device_key="aa"*16)
        >>> ConfigSession("AA:BB", state).final_state.sequence_number
        1
        """

        return self._state

    async def run(self) -> MeshState:
        """Connect to the proxy, send Config AppKey Add and Model App Bind, then disconnect.

        Returns
        -------
        MeshState
            Mesh state advanced past every PDU that was sent (each segment
            counts one).

        Raises
        ------
        BleakError
            If BLE connection or characteristic access fails.
        ConfigFailed
            If the node answers either message with a failure status.
        """
        async with self._client_factory(self.address) as client:
            await client.start_notify(PROXY_DATA_OUT_UUID, self._on_notify)
            try:
                await self._send_app_key_add(client)
                await self._await_status(APP_KEY_STATUS, "AppKey Add")
                await self._send_model_app_bind(client)
                await self._await_status(MODEL_APP_STATUS, "Model App Bind")
            finally:
                try:
                    await client.stop_notify(PROXY_DATA_OUT_UUID)
                except Exception:
                    pass
        return self._state

    def _on_notify(self, _characteristic: object, data: bytearray) -> None:
        logger.debug("config ← device: %s", data.hex())
        access = self._decrypt_from_node(bytes(data))
        if access is None or len(access) < 3:
            return
        opcode, status = access[:2], access[2]
        if opcode in (APP_KEY_STATUS, MODEL_APP_STATUS):
            self._statuses[opcode] = status
            self._status_event.set()

    def _decrypt_from_node(self, proxy_pdu: bytes) -> bytes | None:
        """The access payload of an unsegmented device-key message from the node, or None."""
        if not proxy_pdu or proxy_pdu[0] != 0x00:
            return None
        state = self._state
        try:
            _, enc_key, priv_key = k2(bytes.fromhex(state.network_key))
            deobf = deobfuscate(proxy_pdu[1:], priv_key, state.iv_index)
            if deobf[1] & 0x80:
                return None  # a transport control message, such as a Segment Acknowledgment
            dst, lower = decrypt_network_pdu(deobf, enc_key, state.iv_index)
            src = int.from_bytes(deobf[5:7], "big")
            if src != state.node_address or not lower or lower[0] & 0xC0:
                return None  # another node, segmented, or application-key
            seq = int.from_bytes(deobf[2:5], "big")
            return decrypt_device_key_pdu(
                lower, bytes.fromhex(state.device_key), state.iv_index, seq, src, dst
            )
        except Exception:  # noqa: BLE001 - notifications are untrusted input
            return None

    async def _await_status(self, opcode: bytes, label: str) -> None:
        """Wait for the status answering *label*; raise if it reports a failure."""
        loop = asyncio.get_running_loop()
        deadline = loop.time() + STATUS_TIMEOUT
        while opcode not in self._statuses:
            remaining = deadline - loop.time()
            if remaining <= 0:
                logger.info("config: no status for %s; going on", label)
                return
            self._status_event.clear()
            try:
                await asyncio.wait_for(self._status_event.wait(), remaining)
            except (TimeoutError, asyncio.TimeoutError):
                continue
        status = self._statuses[opcode]
        if status != 0:
            raise ConfigFailed(f"{label} was rejected with status 0x{status:02x}")
        logger.info("config: %s accepted", label)

    async def _send_config_pdu(self, client: BleakClient, access_payload: bytes) -> None:
        """Encrypt *access_payload* with the device key and write it as a proxy PDU.

        Parameters
        ----------
        client : BleakClient
            Connected BleakClient on the Mesh Proxy Service.
        access_payload : bytes
            Unencrypted Config Server access-layer payload.
        """
        state = self._state
        proxy_pdus = pack_proxy_device_key_pdus(
            access_payload=access_payload,
            net_key=bytes.fromhex(state.network_key),
            device_key=bytes.fromhex(state.device_key),
            iv_index=state.iv_index,
            seq=state.sequence_number,
            src=state.provisioner_address,
            dst=state.node_address,
        )
        for proxy_pdu in proxy_pdus:
            self._state = self._state.next_sequence()
            logger.info("config → device: %s", proxy_pdu.hex())
            await client.write_gatt_char(PROXY_DATA_IN_UUID, proxy_pdu, response=False)

    async def _send_app_key_add(self, client: BleakClient) -> None:
        payload = build_config_app_key_add(
            net_key_index=0,
            app_key_index=0,
            app_key=bytes.fromhex(self._state.app_key),
        )
        logger.info("config: sending AppKey Add")
        await self._send_config_pdu(client, payload)

    async def _send_model_app_bind(self, client: BleakClient) -> None:
        payload = build_config_model_app_bind(
            element_address=self._state.node_address,
            app_key_index=0,
            company_id=TELINK_COMPANY_ID,
            model_id=TELINK_VENDOR_MODEL_ID,
        )
        logger.info("config: sending Model App Bind")
        await self._send_config_pdu(client, payload)
