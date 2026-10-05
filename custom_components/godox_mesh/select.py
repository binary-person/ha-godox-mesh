"""Select controls for Godox lights: fan speed, gels, dimming curve and more.

Fan speed
---------

Roughly a third of the mesh range exposes fan speeds over the vendor protocol
(sub-command ``0xF5``). Which speeds a model offers, and the wire code for each,
come from the capability table rather than from per-model code here.

The fan cannot be read back: no status record reports it. So this is an
``assumed_state`` control that shows the last speed Home Assistant selected,
restored across restarts.
"""

from __future__ import annotations

from homeassistant.components.select import SelectEntity
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.restore_state import RestoreEntity

from homeassistant.helpers.dispatcher import (
    async_dispatcher_connect,
    async_dispatcher_send,
)

from .const import (
    GEL_NONE,
    SIGNAL_CCT_RANGE_CHANGED,
    SIGNAL_DIMMING_CURVE_CHANGED,
    SIGNAL_GEL_CHANGED,
    SIGNAL_GEL_LEFT,
    SIGNAL_LIT_BY_COMMAND,
)
from .mesh import GodoxMeshLink
from .models import (
    HOLD,
    SEND_SHOW_ON,
    GodoxConfigEntry,
    GodoxNode,
    GodoxRuntimeData,
    node_device_info,
    while_off_action,
)

PARALLEL_UPDATES = 1


async def async_setup_entry(
    hass: HomeAssistant,
    entry: GodoxConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Create the select controls each node's model actually has."""
    data = entry.runtime_data
    entry_address = entry.unique_id or entry.data[CONF_ADDRESS]
    entities: list[SelectEntity] = []
    for node in data.nodes:
        caps = node.capabilities
        if caps.fan_modes:
            entities.append(GodoxFanModeSelect(data.link, node, entry_address))
        if caps.color_chips:
            entities.append(GodoxColorChipSelect(data, node, entry_address))
        if caps.control_modes:
            entities.append(
                GodoxControlModeSelect(data, node, entry_address, axis="mode")
            )
        if caps.frequencies:
            entities.append(
                GodoxControlModeSelect(data, node, entry_address, axis="frequency")
            )
        if caps.smoothness_modes:
            entities.append(GodoxSmoothnessSelect(data, node, entry_address))
        if caps.has_selfie_cct:
            entities.append(GodoxCctRangeSelect(data, node, entry_address))
        if caps.dimming_curve:
            entities.append(GodoxDimmingCurveSelect(data, node, entry_address))
    async_add_entities(data.provide(entities))


class GodoxFanModeSelect(SelectEntity, RestoreEntity):
    """Cooling fan speed of a Godox light."""

    _attr_has_entity_name = True
    _attr_translation_key = "fan_mode"
    _attr_assumed_state = True

    def __init__(
        self, link: GodoxMeshLink, node: GodoxNode, entry_address: str
    ) -> None:
        """Initialize the fan-speed control."""
        self._link = link
        self._node = node
        self._modes = node.capabilities.fan_modes
        self._attr_options = [mode.name for mode in self._modes]
        node_id = f"{entry_address}_{node.address:04x}"
        self._attr_unique_id = f"{node_id}_fan_mode"
        self._attr_device_info = node_device_info(link, node, entry_address)

    async def async_added_to_hass(self) -> None:
        """Restore the last selected speed, since the light cannot report it."""
        await super().async_added_to_hass()
        if (last_state := await self.async_get_last_state()) is None:
            return
        if last_state.state in self._attr_options:
            self._attr_current_option = last_state.state

    async def async_select_option(self, option: str) -> None:
        """Send the selected fan speed to the light."""
        mode = self._node.capabilities.fan_mode_by_name(option)
        if mode is None:
            raise HomeAssistantError(f"{option!r} is not a supported fan mode")
        await self._link.async_set_fan_mode(self._node.address, mode.code)
        self._attr_current_option = option
        self.async_write_ha_state()


# derives-from: ST-04 @c486a9f28f
# derives-from: ST-08 @985732b5ab
class GodoxColorChipSelect(SelectEntity, RestoreEntity):
    """Lighting gel the light emulates, or none.

    Godox lights can reproduce a lighting gel from a built-in catalogue, and
    the command names one by brand and number rather than by colour -- so the
    list has to come from Godox's own gel catalogue, which is fetched by
    ``scripts/refresh_catalogues.py`` and compiled into ``ir/color_chips.json``.
    Which catalogue version a model uses, and therefore which frame it takes,
    is in the capability table.

    Selecting a gel puts the light into gel mode, which replaces whatever
    colour, colour temperature or effect it was showing (ST-04). Gel mode is
    part of the light entity's state, as an effect is: the light re-sends the
    gel on a brightness change or turn-on, and a colour, colour temperature or
    effect it sends leaves gel mode, which this select then shows as
    ``GEL_NONE``. Picking ``GEL_NONE`` leaves gel mode too, as the effect
    list's "Off" leaves an effect: the light sends its colour. Some families
    write a gel record (``A4``, ``A8``; ST-08, RB-15), but this integration
    does not decode it, so this is an ``assumed_state`` control that restores
    across restarts -- and with it, gel mode.
    """

    _attr_has_entity_name = True
    _attr_translation_key = "color_chip"
    _attr_assumed_state = True

    def __init__(
        self, data: GodoxRuntimeData, node: GodoxNode, entry_address: str
    ) -> None:
        """Initialize the gel control from this model's own catalogue."""
        self._data = data
        self._node = node
        self._chips = node.capabilities.color_chips
        self._attr_options = [GEL_NONE, *(chip.label for chip in self._chips)]
        self._attr_current_option = GEL_NONE
        node_id = f"{entry_address}_{node.address:04x}"
        self._light_unique_id = node_id
        self._attr_unique_id = f"{node_id}_color_chip"
        self._attr_device_info = node_device_info(data.link, node, entry_address)

    async def async_added_to_hass(self) -> None:
        """Restore the last gel, and with it gel mode; follow the light leaving it."""
        await super().async_added_to_hass()
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass,
                SIGNAL_GEL_LEFT.format(node_id=self._light_unique_id),
                self._gel_left,
            )
        )
        if (last_state := await self.async_get_last_state()) is None:
            return
        if last_state.state in self._attr_options and last_state.state != GEL_NONE:
            self._attr_current_option = last_state.state
            self._data.color_chips[self._node.address] = last_state.state

    @callback
    def _gel_left(self) -> None:
        """The light entity sent a colour or effect, which left gel mode."""
        self._attr_current_option = GEL_NONE
        self.async_write_ha_state()

    # derives-from: ST-01 @3b35c3299b
    # derives-from: ST-04 @c486a9f28f
    # derives-from: PW-05 @83da0ab41e
    # derives-from: PW-07 @285f8b8b60
    async def async_select_option(self, option: str) -> None:
        """Send the selected gel to the light, switching it to gel mode (ST-04).

        The frame carries a brightness: the light's own, the one a turn-on
        would restore (ST-01), so picking a gel does not also change how
        bright the room is. While the light entity shows off, what the light
        does with it decides (``while_off_action``, PW-05): after off as 0 %
        it lights any light (PW-07), and after ``FE 01`` the families that
        turn on at a gel frame light; the gel is then sent and the light
        entity shown on. Families that store it are sent it and stay off.
        Where the family is unknown nothing is sent, and the next turn-on
        sends the gel, since the light entity is now in gel mode.

        ``GEL_NONE`` leaves gel mode: the light entity sends its colour if it
        is on, and otherwise its next turn-on does.
        """
        address = self._node.address
        if option == GEL_NONE:
            was_in_gel = self._data.color_chips.pop(address, None) is not None
            self._attr_current_option = GEL_NONE
            self.async_write_ha_state()
            if was_in_gel:
                await self._data.async_tell_light(address, SIGNAL_GEL_CHANGED)
            return
        caps = self._node.capabilities
        if caps.color_chip_by_label(option) is None:
            raise HomeAssistantError(f"{option!r} is not a gel this model has")
        self._data.link.note_command(address)

        brightness_pct = self._data.brightness_pct.get(address, 100.0)
        if self._data.is_on.get(address, False):
            await self._data.async_send_color_chip(self._node, option, brightness_pct)
        else:
            action = while_off_action(self._node, caps.color_chip_frame)
            if action != HOLD:
                await self._data.async_send_color_chip(
                    self._node, option, brightness_pct
                )
                if action == SEND_SHOW_ON:
                    async_dispatcher_send(
                        self.hass,
                        SIGNAL_LIT_BY_COMMAND.format(node_id=self._light_unique_id),
                        brightness_pct,
                    )
        self._attr_current_option = option
        self._data.color_chips[address] = option
        self.async_write_ha_state()
        await self._data.async_tell_light(address, SIGNAL_GEL_CHANGED)


class GodoxControlModeSelect(SelectEntity, RestoreEntity):
    """Output profile, or the mains frequency it is tuned against.

    Two entities, one command. ``changeControlModeParam`` carries the mode and
    the frequency in a single frame, which is why the catalogue lists the same
    models under ``controlMode`` and ``frequency`` -- so each control
    records its half and sends the pair.

    The option names (*Normal* / *Low End* / *Highspeed*, and the frequencies)
    are the catalogue's; the app does not interpret the codes, and what a light
    does with each is not documented anywhere this integration draws on.
    """

    _attr_has_entity_name = True
    _attr_assumed_state = True

    def __init__(
        self,
        data: GodoxRuntimeData,
        node: GodoxNode,
        entry_address: str,
        *,
        axis: str,
    ) -> None:
        """Initialize one half of the control-mode pair."""
        self._data = data
        self._node = node
        self._axis = axis
        caps = node.capabilities
        self._options = caps.control_modes if axis == "mode" else caps.frequencies
        self._attr_translation_key = (
            "control_mode" if axis == "mode" else "mains_frequency"
        )
        self._attr_options = [option.name for option in self._options]
        node_id = f"{entry_address}_{node.address:04x}"
        self._light_unique_id = node_id
        self._attr_unique_id = f"{node_id}_control_{axis}"
        self._attr_device_info = node_device_info(data.link, node, entry_address)

    def _pair(self) -> tuple[int, int]:
        """The node's (mode, frequency), defaulting to each list's first entry."""
        default = (
            self._node.capabilities.control_modes[0].code
            if self._node.capabilities.control_modes
            else 0,
            self._node.capabilities.frequencies[0].code
            if self._node.capabilities.frequencies
            else 0,
        )
        return self._data.control_mode.get(self._node.address, default)

    # derives-from: docs/apk/commands.md#what-opening-more-settings-sends @4344962ce3
    async def async_added_to_hass(self) -> None:
        """Restore the last selection: this integration does not read the register back.

        The vendor app does, when its More-settings screen opens.
        """
        await super().async_added_to_hass()
        if (last_state := await self.async_get_last_state()) is None:
            return
        if last_state.state not in self._attr_options:
            return
        self._attr_current_option = last_state.state
        option = next(o for o in self._options if o.name == last_state.state)
        mode, frequency = self._pair()
        self._data.control_mode[self._node.address] = (
            (option.code, frequency) if self._axis == "mode" else (mode, option.code)
        )

    # derives-from: PW-05 @83da0ab41e
    async def async_select_option(self, option: str) -> None:
        """Record this half and send the pair, following the light if it is off (PW-05)."""
        chosen = self._node.capabilities.option_by_name(self._options, option)
        if chosen is None:
            raise HomeAssistantError(f"{option!r} is not available on this model")
        mode, frequency = self._pair()
        if self._axis == "mode":
            mode = chosen.code
        else:
            frequency = chosen.code
        self._data.control_mode[self._node.address] = (mode, frequency)

        async def send() -> None:
            await self._data.link.async_set_control_mode(
                self._node.address, mode=mode, frequency=frequency
            )

        # Both halves share one frame, and so one write.
        await self._data.async_write_register(
            self.hass, self._node, self._light_unique_id, send
        )
        self._attr_current_option = option
        self.async_write_ha_state()


class GodoxSmoothnessSelect(SelectEntity, RestoreEntity):
    """How the light ramps between levels.

    *Smooth* fades; *OFF* steps immediately, which is what an automation
    driving the light from a sensor usually wants.
    """

    _attr_has_entity_name = True
    _attr_translation_key = "smoothness"
    _attr_assumed_state = True

    def __init__(
        self, data: GodoxRuntimeData, node: GodoxNode, entry_address: str
    ) -> None:
        """Initialize the smoothness control."""
        self._data = data
        self._node = node
        self._options = node.capabilities.smoothness_modes
        self._attr_options = [option.name for option in self._options]
        node_id = f"{entry_address}_{node.address:04x}"
        self._light_unique_id = node_id
        self._attr_unique_id = f"{node_id}_smoothness"
        self._attr_device_info = node_device_info(data.link, node, entry_address)

    # derives-from: docs/apk/commands.md#what-opening-more-settings-sends @4344962ce3
    async def async_added_to_hass(self) -> None:
        """Restore the last selection: this integration does not read the register back.

        The vendor app does, when its More-settings screen opens.
        """
        await super().async_added_to_hass()
        if (last_state := await self.async_get_last_state()) is None:
            return
        if last_state.state in self._attr_options:
            self._attr_current_option = last_state.state

    # derives-from: PW-05 @83da0ab41e
    async def async_select_option(self, option: str) -> None:
        """Send the selected smoothness, following the light if it is off (PW-05)."""
        chosen = self._node.capabilities.option_by_name(self._options, option)
        if chosen is None:
            raise HomeAssistantError(f"{option!r} is not available on this model")

        async def send() -> None:
            await self._data.link.async_set_smoothness(self._node.address, chosen.code)

        await self._data.async_write_register(
            self.hass, self._node, self._light_unique_id, send
        )
        self._attr_current_option = option
        self.async_write_ha_state()


#: Names for the two colour-temperature ranges. "Selfie" is Godox's own word
#: for the narrower one, kept so it matches the vendor app.
RANGE_NORMAL = "Normal"
RANGE_SELFIE = "Selfie"


class GodoxCctRangeSelect(SelectEntity, RestoreEntity):
    """Which of a light's two colour-temperature ranges is in use.

    Some models (the MA5R and MA5R Plus) carry a second, narrower range alongside their main
    one, reached by its own command rather than by ``0xF0``. A Home Assistant
    light has exactly one colour-temperature range, so rather than a second
    light entity this swaps the bounds the existing one advertises -- the
    slider re-scales, and the light entity picks the matching command.
    """

    _attr_has_entity_name = True
    _attr_translation_key = "cct_range"
    _attr_assumed_state = True
    _attr_options = [RANGE_NORMAL, RANGE_SELFIE]

    def __init__(
        self, data: GodoxRuntimeData, node: GodoxNode, entry_address: str
    ) -> None:
        """Initialize the range selector."""
        self._data = data
        self._node = node
        self._attr_current_option = RANGE_NORMAL
        node_id = f"{entry_address}_{node.address:04x}"
        self._light_unique_id = node_id
        self._attr_unique_id = f"{node_id}_cct_range"
        self._attr_device_info = node_device_info(data.link, node, entry_address)

    @property
    def extra_state_attributes(self) -> dict[str, object]:
        """Both ranges, so the choice says what it will do before you make it."""
        caps = self._node.capabilities
        return {
            "normal_range_kelvin": [caps.min_kelvin, caps.max_kelvin],
            "selfie_range_kelvin": [
                caps.selfie_min_kelvin,
                caps.selfie_max_kelvin,
            ],
        }

    async def async_added_to_hass(self) -> None:
        """Restore the last range, since nothing reports it back."""
        await super().async_added_to_hass()
        if (last_state := await self.async_get_last_state()) is None:
            return
        if last_state.state in self._attr_options:
            self._attr_current_option = last_state.state
            self._data.selfie[self._node.address] = (
                last_state.state == RANGE_SELFIE
            )

    async def async_select_option(self, option: str) -> None:
        """Swap the range the light advertises and re-send on the new command."""
        if option not in self._attr_options:
            raise HomeAssistantError(f"{option!r} is not a colour-temperature range")
        self._data.selfie[self._node.address] = option == RANGE_SELFIE
        self._attr_current_option = option
        self.async_write_ha_state()
        await self._data.async_tell_light(self._node.address, SIGNAL_CCT_RANGE_CHANGED)


#: The dimming-curve select's options: none chosen, then the four curves in the
#: vendor app's order, whose position is the value ``F0`` byte 4 carries
#: (ST-11). Their names are translated (strings.json), as the app labels them:
#: Linear, S-Curve, Exponential, Logarithmic.
CURVE_UNSET = "unset"
CURVES = ("linear", "s_curve", "exponential", "logarithmic")


# derives-from: ST-11 @1486b88e70
# derives-from: docs/apk/commands.md#v2-frames-8-bytes @ca2f509936
class GodoxDimmingCurveSelect(SelectEntity, RestoreEntity):
    """The dimming curve the light maps its brightness through (ST-11).

    Offered where the vendor app offers it (``dimmingCurveMode`` 1). The light
    stores the curve from every colour-temperature frame, so while this is
    unset each frame carries ``FF``, which most families ignore, keeping the
    light's own curve -- a TP or TPC light's exponential default among them.
    On SL RF lights ``FF`` resets the curve to linear, and no value keeps it.
    Once a curve is chosen every frame carries it. The light does not report
    its curve, so this shows the last choice, restored across restarts.
    """

    _attr_has_entity_name = True
    _attr_translation_key = "dimming_curve"
    _attr_assumed_state = True
    _attr_options = [CURVE_UNSET, *CURVES]

    def __init__(
        self, data: GodoxRuntimeData, node: GodoxNode, entry_address: str
    ) -> None:
        """Initialize the dimming-curve control, unset."""
        self._data = data
        self._node = node
        self._attr_current_option = CURVE_UNSET
        node_id = f"{entry_address}_{node.address:04x}"
        self._light_unique_id = node_id
        self._attr_unique_id = f"{node_id}_dimming_curve"
        self._attr_device_info = node_device_info(data.link, node, entry_address)

    async def async_added_to_hass(self) -> None:
        """Restore the last choice, since the light does not report it."""
        await super().async_added_to_hass()
        if (last_state := await self.async_get_last_state()) is None:
            return
        if last_state.state in self._attr_options:
            self._store(last_state.state)

    async def async_select_option(self, option: str) -> None:
        """Keep the choice, and have the light re-send colour temperature with it."""
        if option not in self._attr_options:
            raise HomeAssistantError(f"{option!r} is not a dimming curve")
        self._store(option)
        self.async_write_ha_state()
        await self._data.async_tell_light(
            self._node.address, SIGNAL_DIMMING_CURVE_CHANGED
        )

    def _store(self, option: str) -> None:
        self._attr_current_option = option
        if option == CURVE_UNSET:
            self._data.dimming_curve.pop(self._node.address, None)
        else:
            self._data.dimming_curve[self._node.address] = CURVES.index(option)
