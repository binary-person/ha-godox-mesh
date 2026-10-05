"""Runtime types shared across the Godox Bluetooth Mesh platforms."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass, field
from typing import TypeVar

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.entity import Entity

from .capabilities import (
    WHILE_OFF_TURNS_ON,
    WHILE_OFF_STAYS_OFF,
    GodoxCapabilities,
    capabilities_for_radio_id,
)
from .const import (
    DEFAULT_BATTERY_INTERVAL,
    DEFAULT_POLL_INTERVAL,
    DOMAIN,
    FAILED_POLLS_BEFORE_UNAVAILABLE,
    MANUFACTURER,
    SIGNAL_AVAILABILITY_CHANGED,
    SIGNAL_LIT_BY_COMMAND,
)
from .mesh import GodoxMeshLink
from .store import GodoxSequenceStore


_EntityT = TypeVar("_EntityT", bound=Entity)


@dataclass(frozen=True, slots=True)
class GodoxNode:
    """One addressable light on the mesh network."""

    address: int
    name: str
    model: str | None = None
    radio_id: str | None = None
    #: Per-light readback/polling settings, resolved in ``_nodes_from_entry``
    #: (node value, else legacy entry-wide value, else the hard default).
    readback: bool = False
    poll_cct: bool = True
    poll_brightness: bool = True
    power_commands: bool = False
    power_on_first: bool = False
    use_xy: bool = False
    poll_interval: int = DEFAULT_POLL_INTERVAL
    #: Battery reading, separate from state readback; only used on a model
    #: with a battery.
    read_battery: bool = True
    battery_interval: int = DEFAULT_BATTERY_INTERVAL

    @property
    def capabilities(self) -> GodoxCapabilities:
        """Per-model controls (colour range, fan), from the ``radio_id``."""
        return capabilities_for_radio_id(self.radio_id)


#: What a control used while the light entity shows off does with its frame
#: (:func:`while_off_action`): send it and show the light on, send it and keep
#: the light shown off, or hold it for the next turn-on.
SEND_SHOW_ON = "send_show_on"
SEND_KEEP_OFF = "send_keep_off"
HOLD = "hold"

#: The first byte of a register write, which carries no brightness.
REGISTER_FRAME = "FC"


# derives-from: PW-05 @83da0ab41e
# derives-from: PW-06 @4d2bf55cdd
# derives-from: PW-07 @285f8b8b60
# derives-from: ST-10 @abe45607fc
def while_off_action(node: GodoxNode, frame: str) -> str:
    """What to do with *frame* while Home Assistant shows *node* off.

    If the light says so, follow the light: send whenever what the light will
    do is known, and show what it does; hold only where it is not.

    - Off as 0 % (the default) leaves the light on at brightness 0, so the
      family does not matter. A mode frame carries a brightness, the one a
      turn-on would restore, and any non-zero brightness lights it (PW-07):
      send, and show it on. A register write carries none and leaves it at
      0 %: send, and keep it off.
    - Off as ``FE 01``: what the light does is its MCU family's (PW-05). It
      turns on (C1 and C4 at every mode frame, C4 at any register write, C8
      at ``F0`` and ``F7``): send, and show it on. It stores the frame or does
      not act on it (C2, C5, and every other frame): send, and keep it off.
      It lights but stays off inside (C3 at ``F0``/``F3``, PW-06), so that the
      next ``FE 01`` is ignored and ``FE 00`` discards the frame's brightness:
      neither on nor off would be true, so hold. The family is unknown: do
      what the vendor app does (ST-10) -- hold a mode frame while it believes
      the light is off, but send a register write, which it sends whatever it
      believes.
    """
    if not node.power_commands:
        return SEND_KEEP_OFF if frame == REGISTER_FRAME else SEND_SHOW_ON
    while_off = node.capabilities.while_off
    if while_off is None:
        return SEND_KEEP_OFF if frame == REGISTER_FRAME else HOLD
    outcome = while_off.outcome(frame)
    if outcome == WHILE_OFF_TURNS_ON:
        return SEND_SHOW_ON
    if outcome == WHILE_OFF_STAYS_OFF:
        return SEND_KEEP_OFF
    return HOLD


# derives-from: FX-05 @9cdb501975
@dataclass
class GodoxRuntimeData:
    """Everything a platform needs, hung off the config entry."""

    link: GodoxMeshLink
    store: GodoxSequenceStore
    nodes: list[GodoxNode]
    #: Effect speed per node address, set by the number entity and read by the
    #: light when it sends an effect. Older-frame (F3) models on the SH79F6442P
    #: report the running effect's gear in record A3 (FX-05), which a poll
    #: writes back here.
    effect_speeds: dict[int, int] = field(default_factory=dict)
    #: Effect currently running per node address, or None. The speed control
    #: reads it to bound itself to what that effect actually accepts.
    current_effect: dict[int, str | None] = field(default_factory=dict)
    #: Green/magenta tint per node address, set by its number entity and read
    #: by the light when it sends a colour-temperature command. Not read back:
    #: the ``A0`` record carries it on several families (ST-08), undecoded here.
    tints: dict[int, int] = field(default_factory=dict)
    #: The gel each light is in, per node address, by display label: present
    #: only in gel mode. The gel select sets it; the light entity reads it to
    #: re-send the gel on a brightness change, turn-on or 0 % turn-off, and
    #: removes it when a colour, colour temperature or effect leaves gel mode
    #: (ST-04).
    color_chips: dict[int, str] = field(default_factory=dict)
    #: Brightness per node address, as the percentage last sent. The gel
    #: control needs it: its command carries brightness, so without this
    #: picking a gel would also jump the light to full.
    brightness_pct: dict[int, float] = field(default_factory=dict)
    #: CIE xy per node address. The two coordinates travel in one frame, so
    #: the sliders share a value here rather than each holding half of it.
    xy: dict[int, tuple[float, float]] = field(default_factory=dict)
    #: Control mode and mains frequency per node address. They travel in one
    #: frame, so the two selects share a value here.
    control_mode: dict[int, tuple[int, int]] = field(default_factory=dict)
    #: Whether the light entity is in selfie colour-temperature mode, which
    #: swaps the colour-temperature range it advertises.
    selfie: dict[int, bool] = field(default_factory=dict)
    #: Dimming curve per node address, 0-3 in the app's order (ST-11), set by
    #: the dimming-curve select; absent while it is unset.
    dimming_curve: dict[int, int] = field(default_factory=dict)
    #: Whether the light entity shows the light on, per node address, kept by
    #: the light entity so the other controls know (:func:`while_off_action`).
    is_on: dict[int, bool] = field(default_factory=dict)
    #: Unanswered polls in a row per node address, over every reading that is
    #: on (state probes and battery polls). A light is unavailable once it
    #: reaches ``FAILED_POLLS_BEFORE_UNAVAILABLE``; with no reading on, nothing
    #: is counted and a light is never marked unavailable.
    misses: dict[int, int] = field(default_factory=dict)
    #: The light entity's handlers, per node address and keyed by signal name,
    #: for the controls whose value rides its frame (tint, x/y, gear, curve,
    #: range, leaving gel mode). The control awaits the handler, so a send
    #: that fails fails the control's service call.
    light_handlers: dict[int, dict[str, Callable[[], Awaitable[None]]]] = field(
        default_factory=dict
    )

    #: Unique ids of every entity the platforms created this setup, disabled
    #: ones included; setup removes registry entries for any other.
    provided: set[str] = field(default_factory=set)

    def provide(self, entities: Iterable[_EntityT]) -> list[_EntityT]:
        """Record *entities* as this setup's, and hand them on to be added."""
        entities = list(entities)
        self.provided.update(e.unique_id for e in entities if e.unique_id)
        return entities

    async def async_tell_light(self, address: int, signal: str) -> None:
        """Have the light at *address* apply a change to one of its controls."""
        if (handler := self.light_handlers.get(address, {}).get(signal)) is not None:
            await handler()

    # derives-from: GL-02 @385af753a1
    # derives-from: ST-01 @3b35c3299b
    async def async_send_color_chip(
        self, node: GodoxNode, label: str, brightness_pct: float
    ) -> None:
        """Send gel *label* to *node* at *brightness_pct*.

        The frame names the gel by its catalogue number, the ``sortNum``, and
        the light renders it from its own table (GL-02). It carries the one
        brightness the light keeps for every mode (ST-01), so the gel select
        and the light entity both send it at the brightness the light entity
        holds.
        """
        caps = node.capabilities
        chip = caps.color_chip_by_label(label)
        if chip is None:
            raise HomeAssistantError(f"{label!r} is not a gel this model has")
        await self.link.async_set_color_chip(
            node.address,
            brand=chip.brand,
            number=chip.number,
            sub_brand=chip.sub_brand,
            version=caps.color_chip_version,
            brightness_pct=brightness_pct,
        )

    # derives-from: PW-05 @83da0ab41e
    # derives-from: ST-10 @abe45607fc
    async def async_write_register(
        self,
        hass: HomeAssistant,
        node: GodoxNode,
        light_id: str,
        send: Callable[[], Awaitable[None]],
    ) -> None:
        """Send a register write, following the light if it is shown off.

        While the light entity shows on, sent at once. Otherwise as
        :func:`while_off_action` says for a register frame: sent, and the light
        entity told the light is now on where the family turns on at a register
        write (C4); sent, and kept off, everywhere else -- where the family is
        unknown too, as the vendor app sends device settings whatever it
        believes the power state is (ST-10).
        """
        if self.is_on.get(node.address, False):
            await send()
            return
        action = while_off_action(node, REGISTER_FRAME)
        await send()
        if action == SEND_SHOW_ON:
            # A register write carries no brightness: the light comes on at
            # the one it holds, which is the one Home Assistant last sent.
            async_dispatcher_send(
                hass, SIGNAL_LIT_BY_COMMAND.format(node_id=light_id), None
            )

    def available(self, address: int) -> bool:
        """Whether the light at *address* is answering the readings that are on."""
        return self.misses.get(address, 0) < FAILED_POLLS_BEFORE_UNAVAILABLE

    def note_poll(
        self, hass: HomeAssistant, node_id: str, address: int, answered: bool
    ) -> None:
        """Count one poll's outcome, and tell the light's entities if that changed it."""
        was = self.available(address)
        self.misses[address] = 0 if answered else self.misses.get(address, 0) + 1
        if self.available(address) != was:
            async_dispatcher_send(
                hass, SIGNAL_AVAILABILITY_CHANGED.format(node_id=node_id)
            )


def node_device_info(
    link: GodoxMeshLink, node: GodoxNode, entry_address: str
) -> DeviceInfo:
    """The device of *node*, in full, for every one of its entities.

    The platforms are set up concurrently, so whichever registers first
    creates the device: each has to name it, or the entities registered before
    the light's are named after the config entry.
    """
    caps = node.capabilities
    return DeviceInfo(
        identifiers={(DOMAIN, f"{entry_address}_{node.address:04x}")},
        connections=(
            {(dr.CONNECTION_BLUETOOTH, entry_address)}
            if node.address == link.proxy_node_address
            else set()
        ),
        manufacturer=MANUFACTURER,
        model=caps.name or node.model,
        # Which of the three Telink mesh radios this light uses. Purely
        # informational, but it is the thing you need to know before doing
        # anything with its firmware.
        hw_version=caps.chip,
        name=node.name,
    )


# Plain assignment rather than a PEP 695 type statement: this repository
# is linted against Python 3.10, where that syntax does not parse.
GodoxConfigEntry = ConfigEntry[GodoxRuntimeData]
