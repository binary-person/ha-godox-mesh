"""Light platform for Godox Bluetooth Mesh lights."""

from __future__ import annotations

import asyncio
import logging
import time
from datetime import timedelta
from typing import Any

from homeassistant.components.light import (
    ATTR_BRIGHTNESS,
    ATTR_COLOR_MODE,
    ATTR_COLOR_TEMP_KELVIN,
    ATTR_EFFECT,
    ATTR_HS_COLOR,
    ATTR_RGBW_COLOR,
    ATTR_RGBWW_COLOR,
    ATTR_XY_COLOR,
    ColorMode,
    LightEntity,
    LightEntityFeature,
)
from homeassistant.const import CONF_ADDRESS, STATE_ON
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.dispatcher import (
    async_dispatcher_connect,
    async_dispatcher_send,
)
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.restore_state import RestoredExtraData, RestoreEntity
from homeassistant.util.color import brightness_to_value, value_to_brightness

from ._lib.protocol import (
    RGB16_MAX,
    RGB8_MAX,
    RGB_TYPE_RGBW,
    RGB_TYPE_RGBWW,
    BRIGHTNESS_RECORDS,
    SUB_STATUS_CCT,
    SUB_STATUS_EFFECT,
    StatusResponse,
)
from .const import (
    BRIGHTNESS_SCALE,
    DIMMING_CURVE_UNSET,
    DOMAIN,
    EFFECT_OFF,
    MAX_POLL_INTERVAL,
    MIN_POLL_INTERVAL,
    POWER_ON_SETTLE_SECONDS,
    SIGNAL_EFFECT_CHANGED,
    SIGNAL_EFFECT_SPEED_CHANGED,
    SIGNAL_CCT_RANGE_CHANGED,
    SIGNAL_AVAILABILITY_CHANGED,
    SIGNAL_DIMMING_CURVE_CHANGED,
    SIGNAL_GEL_CHANGED,
    SIGNAL_GEL_LEFT,
    SIGNAL_LIT_BY_COMMAND,
    SIGNAL_TINT_CHANGED,
    SIGNAL_XY_CHANGED,
)
from .models import GodoxConfigEntry, GodoxNode, GodoxRuntimeData, node_device_info

# Every command shares one BLE connection and one mesh sequence counter, so
# service calls must not overlap.
_LOGGER = logging.getLogger(__name__)

PARALLEL_UPDATES = 1

DEFAULT_KELVIN = 5600


async def async_setup_entry(
    hass: HomeAssistant,
    entry: GodoxConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up one light entity per configured mesh node."""
    data = entry.runtime_data
    # Identity comes from the config entry, never from the live connection.
    # The node used to enter the mesh changes as lights come and go; letting
    # entity and device identity follow it would rename everything on failover
    # and take the user's history and automations with it.
    entry_address = entry.unique_id or entry.data[CONF_ADDRESS]
    # Readback/poll settings are per-node now (on GodoxNode); the light reads
    # them itself and drives its own poll timer, so nothing entry-wide here.
    async_add_entities(data.provide(GodoxLight(data, node, entry_address) for node in data.nodes))


class GodoxLight(LightEntity, RestoreEntity):
    """A Godox mesh light addressed by unicast address.

    When the user opts in, state is polled from record ``03``, the MCU's most
    recent frame (RB-06): brightness and colour temperature, and on models with
    the older effect frame the running effect and its gear (FX-05). Power is in
    no record (RB-10), so by default "off" is sent as 0 % brightness and read
    back the same way; a light set to use the power command instead shows
    whatever was last commanded for on/off. State is restored across restarts
    so that a brightness change does not first have to guess a starting point.
    """

    _attr_has_entity_name = True
    _attr_name = None
    _attr_should_poll = False
    _attr_assumed_state = True

    def __init__(
        self,
        data: GodoxRuntimeData,
        node: GodoxNode,
        entry_address: str,
    ) -> None:
        """Initialize the light."""
        self._data = data
        self._link = data.link
        self._node = node
        # Readback is per-light and driven by a timer (see async_added_to_hass),
        # not Home Assistant's poll loop -- so a light without it shows what was
        # last commanded (assumed state).
        self._attr_assumed_state = not node.readback
        # Probes in a row with nothing heard from the light. A polled light that
        # stays silent is shown unavailable after a few; an un-polled light never
        # probes, so it has no availability signal and stays available.
        self._last_probe: float | None = None
        #: Whether a probe is still waiting for the link (provisioning or a
        #: slow connect can hold it for tens of seconds).
        self._probing = False
        self._poll_cct = node.poll_cct
        self._poll_brightness = node.poll_brightness
        self._power_commands = node.power_commands
        self._power_on_first = node.power_on_first
        # Whether the light is off because Home Assistant sent FE 01, a flag
        # the light does not save (ST-05); see _availability_changed.
        self._off_by_power_command = False
        #: Whether both versions have been answered; until then they are read
        #: again each time the light comes back from unavailable.
        self._versions_read = False
        caps = node.capabilities
        # Controls come from the model's capabilities, not a hardcoded range: a
        # fixed-daylight light is brightness-only, a bi-colour light exposes its
        # own colour-temperature range, and a full-colour light additionally
        # gets hue/saturation and, where the model has them, direct channels.
        modes = caps.color_modes_for(use_xy=node.use_xy)
        mode = caps.color_mode if ColorMode.XY not in modes else (
            ColorMode.COLOR_TEMP if ColorMode.COLOR_TEMP in modes else ColorMode.XY
        )
        self._attr_supported_color_modes = modes
        self._attr_color_mode = mode
        self._supports_cct = ColorMode.COLOR_TEMP in modes
        # Effects are per-model too, and named: the catalogue says which ones a
        # light ships, so an SL200III Bi offers Lightning and Candle rather
        # than a fixed list of "Effect 3" across the whole range. A model with
        # no known effects advertises no effect support at all.
        self._effects = caps.effects
        if self._effects:
            self._attr_supported_features = LightEntityFeature.EFFECT
            # Home Assistant offers no other way to clear an effect, so the
            # list leads with an explicit off entry. Selecting it sends a
            # colour-temperature command, which a light that handles one treats
            # as leaving effect mode (ST-04; see EFFECT_OFF).
            self._attr_effect_list = [EFFECT_OFF] + [e.label for e in self._effects]
        node_id = f"{entry_address}_{node.address:04x}"
        self._attr_unique_id = node_id
        self._attr_device_info = node_device_info(self._link, node, entry_address)
        self._set_on(False)
        self._attr_brightness = 255
        if self._supports_cct:
            self._attr_color_temp_kelvin = self._clamp_kelvin(DEFAULT_KELVIN)
        if ColorMode.HS in modes:
            self._attr_hs_color = (0.0, 0.0)
        if ColorMode.XY in modes:
            # D65, the same neutral the vendor app's xy screen opens on.
            self._attr_xy_color = (0.3127, 0.3290)
        self._attr_effect = None

    # derives-from: VR-01 @9eb521c451
    # derives-from: VR-02 @5250beb4f3
    async def async_added_to_hass(self) -> None:
        """Restore the last commanded state, and follow tint changes."""
        await super().async_added_to_hass()
        # Battery polls count towards availability too, so follow the shared
        # count rather than only this entity's own probes.
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass,
                SIGNAL_AVAILABILITY_CHANGED.format(node_id=self._attr_unique_id),
                self._availability_changed,
            )
        )
        # The controls whose value rides this light's frame hand changes over
        # through handlers they await (GodoxRuntimeData.async_tell_light).
        handlers = self._data.light_handlers.setdefault(self._node.address, {})
        handlers.update(
            {
                SIGNAL_TINT_CHANGED: self._async_tint_changed,
                SIGNAL_DIMMING_CURVE_CHANGED: self._async_tint_changed,
                SIGNAL_CCT_RANGE_CHANGED: self._async_cct_range_changed,
                SIGNAL_GEL_CHANGED: self._async_gel_changed,
                SIGNAL_XY_CHANGED: self._async_coordinate_changed,
                SIGNAL_EFFECT_SPEED_CHANGED: self._async_effect_speed_changed,
            }
        )
        self.async_on_remove(
            lambda: self._data.light_handlers.pop(self._node.address, None)
        )
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass,
                SIGNAL_LIT_BY_COMMAND.format(node_id=self._attr_unique_id),
                self._lit_by_command,
            )
        )
        await self._async_restore()
        # The gel control's frame carries brightness too, so it has to know
        # what a turn-on would restore, before the first turn-on.
        self._data.brightness_pct[self._node.address] = self._brightness_pct()
        # Versions are read for every light (VR-01, VR-02): the Bluetooth chip
        # answers both, whatever the model.
        self._schedule_version_read()
        if self._node.readback:
            # Polling is a lossy probe: the timer only sends a request, and the
            # link hands this entity every reply it can trust, whenever it comes.
            # Probe once now, after the restore, so live state wins over saved;
            # not awaited, so connecting to an unreachable mesh does not hold
            # up setup.
            self.async_on_remove(
                self._link.register_status_handler(self._node.address, self._on_status)
            )
            self.hass.async_create_task(self.async_update())
            interval = timedelta(
                seconds=max(
                    MIN_POLL_INTERVAL,
                    min(MAX_POLL_INTERVAL, self._node.poll_interval),
                )
            )
            self.async_on_remove(
                async_track_time_interval(
                    self.hass, self._async_interval_poll, interval
                )
            )

    # derives-from: VR-01 @9eb521c451
    # derives-from: VR-02 @5250beb4f3
    async def _async_read_versions(self) -> None:
        """Show the Bluetooth and MCU versions on this light's device.

        Each read stands alone, so one unanswered read does not drop the
        other's answer. Until both are answered, they are read again whenever
        the light comes back from unavailable (:meth:`_availability_changed`).
        """
        try:
            bluetooth: str = f"{await self._link.async_request_version(self._node.address):#04x}"
        except HomeAssistantError as err:
            _LOGGER.debug("Bluetooth version read for %s failed: %s", self._node.name, err)
            bluetooth = "not answered"
        try:
            mcu = str(await self._link.async_request_mcu_version(self._node.address))
        except HomeAssistantError as err:
            _LOGGER.debug("MCU version read for %s failed: %s", self._node.name, err)
            mcu = "not answered"
        self._versions_read = "not answered" not in (bluetooth, mcu)
        if bluetooth == mcu == "not answered":
            return
        registry = dr.async_get(self.hass)
        if (device := registry.async_get_device(
            identifiers={(DOMAIN, self._attr_unique_id)}
        )) is not None:
            registry.async_update_device(
                device.id, sw_version=f"Bluetooth {bluetooth}, MCU {mcu}"
            )

    @callback
    def _schedule_version_read(self) -> None:
        """Read the versions in the background, so an unreachable light holds nothing up."""
        self.async_on_remove(
            self.hass.async_create_background_task(
                self._async_read_versions(), f"{DOMAIN} versions {self._node.name}"
            ).cancel
        )

    @property
    def extra_restore_state_data(self) -> RestoredExtraData:
        """How the light was switched off, and its brightness.

        Neither is in the saved attributes of a light that was unavailable,
        which carry nothing.
        """
        return RestoredExtraData(
            {
                "off_by_power_command": self._off_by_power_command,
                "brightness": self._attr_brightness,
            }
        )

    async def _async_restore(self) -> None:
        """Restore the last state Home Assistant saved for this light."""
        if (last_state := await self.async_get_last_state()) is None:
            return
        self._set_on(last_state.state == STATE_ON)
        extra = await self.async_get_last_extra_data()
        saved = extra.as_dict() if extra is not None else {}
        if "off_by_power_command" in saved:
            self._off_by_power_command = bool(saved["off_by_power_command"])
        else:
            # Saved before this was recorded: an off light was switched off by
            # whichever method is set now.
            self._off_by_power_command = not self._attr_is_on and self._power_commands
        if (
            brightness := last_state.attributes.get(ATTR_BRIGHTNESS, saved.get("brightness"))
        ) is not None:
            self._attr_brightness = int(brightness)
        if (
            ColorMode.COLOR_TEMP in self._attr_supported_color_modes
            and (kelvin := last_state.attributes.get(ATTR_COLOR_TEMP_KELVIN)) is not None
        ):
            self._attr_color_temp_kelvin = self._clamp_kelvin(int(kelvin))
        # Colour has to come back too, and with the mode that produced it: a
        # light restored into COLOR_TEMP after the user left it on a colour
        # would jump back to white on the next brightness change.
        if (
            ColorMode.HS in self._attr_supported_color_modes
            and (hs := last_state.attributes.get(ATTR_HS_COLOR)) is not None
        ):
            self._attr_hs_color = (float(hs[0]), float(hs[1]))
        if (
            ColorMode.RGBW in self._attr_supported_color_modes
            and (rgbw := last_state.attributes.get(ATTR_RGBW_COLOR)) is not None
        ):
            self._attr_rgbw_color = tuple(int(c) for c in rgbw)  # type: ignore[assignment]
        if (
            ColorMode.RGBWW in self._attr_supported_color_modes
            and (rgbww := last_state.attributes.get(ATTR_RGBWW_COLOR)) is not None
        ):
            self._attr_rgbww_color = tuple(int(c) for c in rgbww)  # type: ignore[assignment]
        if (
            ColorMode.XY in self._attr_supported_color_modes
            and (xy := last_state.attributes.get(ATTR_XY_COLOR)) is not None
        ):
            self._attr_xy_color = (float(xy[0]), float(xy[1]))
            self._data.xy[self._node.address] = self._attr_xy_color
        restored_mode = last_state.attributes.get(ATTR_COLOR_MODE)
        if restored_mode in {m.value for m in self._attr_supported_color_modes}:
            self._attr_color_mode = ColorMode(restored_mode)
        # Restore by resolving the name rather than matching the list, so a
        # state saved before effects were annotated with their speed count
        # still comes back as the same effect.
        restored_effect = last_state.attributes.get(ATTR_EFFECT)
        if restored_effect:
            effect = self._node.capabilities.effect_by_name(restored_effect)
            if effect is not None:
                self._attr_effect = effect.label
                # Share it, or the speed control comes back bound to the
                # model's widest range rather than this effect's.
                self._data.current_effect[self._node.address] = effect.label
                async_dispatcher_send(
                    self.hass,
                    SIGNAL_EFFECT_CHANGED.format(node_id=self._attr_unique_id),
                )

    # derives-from: PW-05 @83da0ab41e
    # derives-from: ST-04 @c486a9f28f
    async def _async_coordinate_changed(self) -> None:
        """Re-send the xy frame when one of the coordinate sliders moves.

        While the light is off the pair is only kept, and a turn-on in xy mode
        sends it.
        """
        stored = self._data.xy.get(self._node.address)
        if stored is None or stored == self._attr_xy_color:
            return
        self._attr_xy_color = stored
        if not self._attr_is_on:
            self.async_write_ha_state()
            return
        self._attr_color_mode = ColorMode.XY
        self._attr_effect = None
        self._leave_gel()
        self.async_write_ha_state()
        self._link.note_command(self._node.address)
        await self._async_send_color(self._brightness_pct())

    # derives-from: PW-05 @83da0ab41e
    # derives-from: ST-04 @c486a9f28f
    async def _async_tint_changed(self) -> None:
        """Re-send the colour-temperature frame so a new tint takes effect.

        Only in colour-temperature mode, with no effect running and no gel:
        the frame would switch a light in any other mode to colour temperature
        (ST-04).
        """
        if (
            not self._attr_is_on
            or self._attr_color_mode is not ColorMode.COLOR_TEMP
            or self._attr_effect is not None
            or self._gel is not None
        ):
            return
        self._link.note_command(self._node.address)
        await self._async_send_color(self._brightness_pct())

    # derives-from: PW-05 @83da0ab41e
    @callback
    def _lit_by_command(self, brightness_pct: float | None) -> None:
        """Another control's frame, sent while this shows off, lit the light.

        Follow the light: show it on, at the brightness the frame carried, or
        at the one it holds when the frame carried none (a register write).
        """
        self._set_on(True)
        if brightness_pct is not None and brightness_pct != self._brightness_pct():
            self._attr_brightness = value_to_brightness(BRIGHTNESS_SCALE, brightness_pct)
        self.async_write_ha_state()

    @property
    def _gel(self) -> str | None:
        """The gel the light is in, or ``None`` outside gel mode."""
        return self._data.color_chips.get(self._node.address)

    # derives-from: ST-04 @c486a9f28f
    def _leave_gel(self) -> None:
        """A colour, colour temperature or effect is being sent: gel mode ends.

        Any mode frame takes a light out of gel mode (ST-04), so the gel
        select is told to show no gel.
        """
        if self._data.color_chips.pop(self._node.address, None) is not None:
            async_dispatcher_send(
                self.hass, SIGNAL_GEL_LEFT.format(node_id=self._attr_unique_id)
            )

    # derives-from: ST-04 @c486a9f28f
    async def _async_gel_changed(self) -> None:
        """The gel select entered or left gel mode.

        A gel replaces a running effect (ST-04). Leaving gel mode from the
        select, like the effect list's "Off", sends the light's colour while
        it is on; while it is off, the next turn-on does.
        """
        if self._gel is not None:
            self._set_effect(None)
            self.async_write_ha_state()
            return
        if not self._attr_is_on:
            return
        self._link.note_command(self._node.address)
        if self._attr_effect is not None:
            await self._async_send_effect(self._brightness_pct())
        else:
            await self._async_send_color(self._brightness_pct())

    def _set_on(self, on: bool) -> None:
        """Set the on state, and share it so the other controls can follow it."""
        self._attr_is_on = on
        self._data.is_on[self._node.address] = on
        if on:
            self._off_by_power_command = False

    # derives-from: ST-05 @a965c71b40
    # derives-from: ST-07 @531cf2b509
    @callback
    def _availability_changed(self) -> None:
        """Follow the shared availability count; a light back from a power cut may be on.

        A light switched off with ``FE 01`` comes back on after a power cut,
        since the flag is never saved, in its saved state (ST-05, ST-07). A
        power cut shows only as the light going unavailable and answering
        again, so on that return a light Home Assistant shows off by the power
        command is shown on, at the brightness Home Assistant last sent --
        where its firmware boots on (``boots_on``). Not where the family is
        unknown or the model waits for its power key, and not after a 0 % off,
        which the light saves: it comes back on, but dark.
        """
        if (
            self.available
            and self._off_by_power_command
            and not self._attr_is_on
            and self._node.capabilities.boots_on is True
        ):
            self._set_on(True)
        if self.available and not self._versions_read:
            self._schedule_version_read()
        self.async_write_ha_state()

    # derives-from: ST-05 @a965c71b40
    async def _async_power_off(self) -> None:
        """Send ``FE 01``, and remember it: the light does not save the flag (ST-05)."""
        await self._link.async_turn_off(self._node.address)
        self._off_by_power_command = True

    # derives-from: ST-05 @a965c71b40
    async def _async_power_on(self) -> None:
        """Send ``FE 00``, which clears the flag ``FE 01`` set (ST-05), then let it settle."""
        await self._link.async_turn_on(self._node.address)
        self._off_by_power_command = False
        await asyncio.sleep(POWER_ON_SETTLE_SECONDS)

    # derives-from: PW-05 @83da0ab41e
    # derives-from: ST-04 @c486a9f28f
    async def _async_effect_speed_changed(self) -> None:
        """Re-send the running effect so a new speed takes effect immediately.

        Speed rides the effect frame, so -- like tint -- it applies only when
        that frame is sent again; without this the slider would do nothing until
        the effect was picked afresh. Only while an effect runs: the frame would
        switch a light in any other mode to effect mode (ST-04).
        """
        if not self._attr_is_on or self._attr_effect is None:
            return
        self._link.note_command(self._node.address)
        await self._async_send_effect(self._brightness_pct())

    def _effect_symbol(self, name: str) -> int:
        """Map a displayed effect name back to this model's wire symbol."""
        effect = self._node.capabilities.effect_by_name(name)
        if effect is None:
            raise HomeAssistantError(f"{name!r} is not a supported effect")
        return effect.symbol

    @property
    def _selfie(self) -> bool:
        """Whether this light is currently in its selfie range."""
        return bool(self._data.selfie.get(self._node.address))

    @property
    def min_color_temp_kelvin(self) -> int:
        """Low bound of whichever colour-temperature range is selected.

        A few models carry a second, narrower range reached by its own command.
        Home Assistant reads the bounds out of ``capability_attributes`` on
        every state write rather than caching them at registration, so swapping
        them at runtime works and the slider re-scales.
        """
        caps = self._node.capabilities
        if self._selfie and caps.has_selfie_cct:
            return caps.selfie_min_kelvin
        return caps.min_kelvin

    @property
    def max_color_temp_kelvin(self) -> int:
        """High bound of whichever colour-temperature range is selected."""
        caps = self._node.capabilities
        if self._selfie and caps.has_selfie_cct:
            return caps.selfie_max_kelvin
        return caps.max_kelvin

    # derives-from: PW-05 @83da0ab41e
    # derives-from: ST-04 @c486a9f28f
    async def _async_cct_range_changed(self) -> None:
        """Re-clamp, and re-send after a switch between the two ranges.

        While the light is off only the clamp happens: the mode it is in stays
        until the next turn-on, which sends colour temperature on the new range
        if it is in that mode.
        """
        self._attr_color_temp_kelvin = self._clamp_kelvin(
            self._attr_color_temp_kelvin or self.min_color_temp_kelvin
        )
        if not self._attr_is_on:
            self.async_write_ha_state()
            return
        self._attr_color_mode = ColorMode.COLOR_TEMP
        self._attr_effect = None
        self._leave_gel()
        self.async_write_ha_state()
        self._link.note_command(self._node.address)
        await self._async_send_color(self._brightness_pct())

    # derives-from: ST-01 @3b35c3299b
    def _brightness_pct(self) -> float:
        """Brightness as the percentage the wire carries.

        Home Assistant's 0-255 is finer than whole percent but coarser than the
        tenths the protocol can encode, so on a model that accepts tenths the
        value is kept fractional rather than rounded to the nearest percent.
        Models that only take whole percent round to nearest, with a floor of 1
        so a non-zero brightness never becomes an off. Rounding up instead would
        bias every setting a percent high: 255 does not divide into 100, so the
        0-255 round trip lands just above the integer (45 -> 45.098), which a
        ceil would snap to 46 on the light's panel.
        """
        raw = brightness_to_value(BRIGHTNESS_SCALE, self._attr_brightness or 255)
        if self._node.capabilities.brightness_steps == 1000:
            return round(raw, 1)
        return float(max(1, round(raw)))

    # derives-from: RB-10 @f671c98ed2
    # derives-from: ST-01 @3b35c3299b
    # derives-from: ST-04 @c486a9f28f
    # derives-from: PW-05 @83da0ab41e
    # derives-from: PW-07 @285f8b8b60
    # derives-from: docs/apk/state.md#what-each-action-writes-and-sends @d8bdb9cc67
    async def async_turn_on(self, **kwargs: Any) -> None:
        """Turn the light on, and apply brightness, colour or effect.

        The protocol has one command per colour mode and they are mutually
        exclusive: on a light that handles the command, sending any of them
        takes the light out of whichever mode it was in, gels and effects
        included (ST-04). So exactly one is chosen here, from whichever
        attribute the service call carried; a call that asks for a colour or
        an effect leaves gel mode.

        Otherwise the mode the light is in is re-sent at the brightness, one
        brightness for every mode (ST-01), as the vendor app re-sends the mode
        it shows: the gel in gel mode, the running effect, or the colour. A
        gel picked while the light was off and not sent, where its family is
        unknown (PW-05), goes out this way, as the app's power-on sends what
        it stored (ST-10).
        """
        if (
            (effect := kwargs.get(ATTR_EFFECT)) is not None
            and effect != EFFECT_OFF
            and self._node.capabilities.effect_by_name(effect) is None
        ):
            # Home Assistant does not check an effect against the list; reject
            # it before anything changes, gel mode included.
            raise ServiceValidationError(f"{effect!r} is not an effect this light has")
        asks_for_mode = any(
            key in kwargs
            for key in (
                ATTR_COLOR_TEMP_KELVIN,
                ATTR_HS_COLOR,
                ATTR_RGBW_COLOR,
                ATTR_RGBWW_COLOR,
                ATTR_XY_COLOR,
                ATTR_EFFECT,
            )
        )
        if asks_for_mode:
            self._leave_gel()
        if (kelvin := kwargs.get(ATTR_COLOR_TEMP_KELVIN)) is not None:
            # Home Assistant does not clamp to the entity's advertised range,
            # and the library rejects anything outside it.
            self._attr_color_temp_kelvin = self._clamp_kelvin(int(kelvin))
            self._attr_color_mode = ColorMode.COLOR_TEMP
            self._attr_effect = None
        if (hs_color := kwargs.get(ATTR_HS_COLOR)) is not None:
            self._attr_hs_color = (float(hs_color[0]), float(hs_color[1]))
            self._attr_color_mode = ColorMode.HS
            self._attr_effect = None
        if (rgbw := kwargs.get(ATTR_RGBW_COLOR)) is not None:
            self._attr_rgbw_color = tuple(int(c) for c in rgbw)  # type: ignore[assignment]
            self._attr_color_mode = ColorMode.RGBW
            self._attr_effect = None
        if (xy_color := kwargs.get(ATTR_XY_COLOR)) is not None:
            self._attr_xy_color = (float(xy_color[0]), float(xy_color[1]))
            self._data.xy[self._node.address] = self._attr_xy_color
            self._attr_color_mode = ColorMode.XY
            self._attr_effect = None
        if (rgbww := kwargs.get(ATTR_RGBWW_COLOR)) is not None:
            self._attr_rgbww_color = tuple(int(c) for c in rgbww)  # type: ignore[assignment]
            self._attr_color_mode = ColorMode.RGBWW
            self._attr_effect = None
        if (brightness := kwargs.get(ATTR_BRIGHTNESS)) is not None:
            self._attr_brightness = int(brightness)
        if (effect := kwargs.get(ATTR_EFFECT)) is not None:
            self._attr_effect = None if effect == EFFECT_OFF else effect

        self._link.note_command(self._node.address)
        if self._power_commands or (self._power_on_first and not self._attr_is_on):
            # With power commands, sent on every turn-on: a light switched off
            # at its own panel cannot be seen to be off (RB-10), and FE 00 to a
            # light already on is harmless. Without them, only when chosen and
            # only from off, to bring back a light switched off by the power
            # command elsewhere. The wait lets the light finish switching on
            # before the next command.
            await self._async_power_on()
            # The light is on now, even if the mode frame below fails.
            self._set_on(True)

        brightness_pct = self._brightness_pct()
        # The gel control's command carries brightness too, so it needs to know
        # what the light is at or picking a gel would jump it to full.
        self._data.brightness_pct[self._node.address] = brightness_pct
        try:
            if (gel := self._gel) is not None:
                await self._data.async_send_color_chip(self._node, gel, brightness_pct)
            elif self._attr_effect is not None:
                await self._async_send_effect(brightness_pct)
            else:
                await self._async_send_color(brightness_pct)
        except HomeAssistantError:
            # A power-on that went out before this still shows.
            self.async_write_ha_state()
            raise
        self._set_on(True)
        # Commands are never acknowledged, so a successful one proves only that
        # the gateway link is up, not that this light heard it; availability is
        # left to the polls.
        self.async_write_ha_state()
        # Tell the speed control which effect is running, so it can show that
        # effect's range rather than the model's widest.
        self._data.current_effect[self._node.address] = self._attr_effect
        async_dispatcher_send(
            self.hass, SIGNAL_EFFECT_CHANGED.format(node_id=self._attr_unique_id)
        )
        if self._attr_color_mode is ColorMode.XY:
            # The coordinate sliders read the shared pair, so they have to be
            # told when a colour set on the light -- or on the colour wheel --
            # moved it underneath them.
            async_dispatcher_send(
                self.hass, SIGNAL_XY_CHANGED.format(node_id=self._attr_unique_id)
            )

    # derives-from: FX-04 @bb4ef761d4
    async def _async_send_effect(self, brightness_pct: float) -> None:
        """Send the current effect at the current speed."""
        if self._attr_effect is None:
            return
        effect = self._node.capabilities.effect_by_name(self._attr_effect)
        # Speed comes from the separate number entity, clamped to what this
        # particular effect accepts -- they differ within one model. Until it
        # is set, None: the effect then starts where the vendor app starts it.
        chosen = self._data.effect_speeds.get(self._node.address)
        speed = (
            None if chosen is None else min(chosen, effect.speed_max if effect else 0)
        )
        await self._link.async_set_effect(
            self._node.address,
            effect=self._effect_symbol(self._attr_effect),
            brightness_pct=brightness_pct,
            speed=speed,
            effect_version=self._node.capabilities.effect_version,
        )

    async def _async_send_color(self, brightness_pct: float) -> None:
        """Send whichever colour command matches the light's current mode."""
        caps = self._node.capabilities
        mode = self._attr_color_mode

        if mode is ColorMode.HS and self._attr_hs_color is not None:
            hue, saturation = self._attr_hs_color
            # The wire units are Home Assistant's own: degrees and percent.
            await self._link.async_set_hsi(
                self._node.address,
                hue=round(hue),
                saturation=round(saturation),
                brightness_pct=brightness_pct,
            )
            return

        if mode is ColorMode.XY and self._attr_xy_color is not None:
            x, y = self._attr_xy_color
            self._data.xy[self._node.address] = (x, y)
            await self._link.async_set_xy(
                self._node.address, x=x, y=y, brightness_pct=brightness_pct
            )
            return

        if mode is ColorMode.RGBW and self._attr_rgbw_color is not None:
            red, green, blue, white = self._attr_rgbw_color
            await self._async_send_channels(
                (red, green, blue), (white, 0, 0), RGB_TYPE_RGBW, brightness_pct
            )
            return

        if mode is ColorMode.RGBWW and self._attr_rgbww_color is not None:
            red, green, blue, cold, warm = self._attr_rgbww_color
            await self._async_send_channels(
                (red, green, blue), (cold, warm, 0), RGB_TYPE_RGBWW, brightness_pct
            )
            return

        kelvin = self._attr_color_temp_kelvin or self.min_color_temp_kelvin
        if self._selfie and caps.has_selfie_cct:
            # The selfie range has its own command; the 0xF0 frame drives the
            # main range only.
            await self._link.async_set_selfie_cct(
                self._node.address, brightness_pct=brightness_pct, kelvin=kelvin
            )
            return
        await self._link.async_set_light(
            self._node.address,
            brightness_pct=brightness_pct,
            kelvin=kelvin,
            min_kelvin=self.min_color_temp_kelvin,
            max_kelvin=self.max_color_temp_kelvin,
            gm=self._data.tints.get(self._node.address, 0),
            supports_gm=caps.has_tint,
            circle=self._dimming_curve(),
        )

    # derives-from: ST-11 @1486b88e70
    def _dimming_curve(self) -> int:
        """``F0`` byte 4: the chosen curve, or none while the select is unset.

        On a model the app offers a curve on, the select's choice, else
        ``DIMMING_CURVE_UNSET``, which most families ignore, so the light keeps
        its own curve (on SL RF lights it resets to linear; nothing keeps it
        there). On any other model 0, linear, as the vendor app always sends
        there (ST-11).
        """
        if not self._node.capabilities.dimming_curve:
            return 0
        return self._data.dimming_curve.get(self._node.address, DIMMING_CURVE_UNSET)

    # derives-from: docs/apk/commands.md#v3-frames-variable-length @13871f656d
    async def _async_send_channels(
        self,
        rgb: tuple[int, int, int],
        extra: tuple[int, int, int],
        rgb_type: int,
        brightness_pct: float,
    ) -> None:
        """Send direct channel values in whichever format this model takes.

        Home Assistant always hands over 0-255 per channel. Models whose
        ``rgbDisplay`` is 1 or 2 take sixteen-bit values scaled to 0-1000
        instead, so those are rescaled here rather than in the protocol layer,
        which stays a faithful record of the wire format.
        """
        caps = self._node.capabilities
        wide = caps.rgb_display != 0
        if wide:
            scale = RGB16_MAX / RGB8_MAX
            rgb = tuple(round(c * scale) for c in rgb)  # type: ignore[assignment]
            extra = tuple(round(c * scale) for c in extra)  # type: ignore[assignment]
        red, green, blue = rgb
        await self._link.async_set_rgbw(
            self._node.address,
            red=red,
            green=green,
            blue=blue,
            white=extra[0],
            brightness_pct=brightness_pct,
            wide=wide,
            rgb_type=rgb_type,
            extra=extra,
        )

    @property
    def available(self) -> bool:
        """Unavailable after repeated unanswered polls of any reading that is on."""
        return self._data.available(self._node.address)

    # derives-from: RB-01 @7146695752
    # derives-from: RB-08 @7594f0b884
    # derives-from: RB-14 @275a13c9ae
    async def _async_interval_poll(self, _now: object = None) -> None:
        """Timer callback: account for the last probe, then send the next.

        The last probe counts as answered if anything at all was heard from
        the light since -- a segment of a long reply included (RB-08). The
        chip answers from RAM whether the light is on or off (RB-01), so
        silence means it was not reached; a light busy resending a long reply
        (RB-14) is answered at the next probe.

        A probe still waiting for the link has not been sent: the tick neither
        counts it nor queues another behind it.
        """
        if self._probing:
            return
        heard = self._link.last_heard_at(self._node.address)
        if self._last_probe is not None:
            self._data.note_poll(
                self.hass,
                self._attr_unique_id or "",
                self._node.address,
                heard is not None and heard >= self._last_probe,
            )
        await self.async_update()
        self.async_write_ha_state()

    async def async_update(self) -> None:
        """Probe the light. Its reply, if any, arrives in :meth:`_on_status`.

        The probe counts from when it was written, not from when it started
        waiting for the link.
        """
        self._probing = True
        try:
            await self._link.async_probe_status(self._node.address)
        except HomeAssistantError as err:
            # The gateway link itself failed; the next timer tick counts the
            # probe as unanswered, as for a light that did not reply.
            _LOGGER.debug("status probe for %s failed: %s", self._node.name, err)
            self._last_probe = time.monotonic()
        else:
            self._last_probe = self._link.probed_at(self._node.address)
        finally:
            self._probing = False

    # derives-from: RB-06 @36eb9aecaa
    # derives-from: ST-08 @985732b5ab
    # derives-from: RB-15 @04e611381f
    @callback
    def _on_status(self, status: StatusResponse) -> None:
        """A reply the link trusts: it answers a recent probe and no command overlaps it."""
        self._data.note_poll(
            self.hass, self._attr_unique_id or "", self._node.address, True
        )
        if status.sub_command not in BRIGHTNESS_RECORDS:
            # Record 03 holds a record without a brightness -- a battery MCU's
            # A6 update, say (RB-06). Ask for the mode record directly, but only
            # one that holds the current mode: in a colour mode A0 is the last
            # colour-temperature state, and a newer-frame light never writes
            # A3 (ST-08), so either would apply a stale record.
            record = self._mode_record()
            if record is not None:
                self.hass.async_create_background_task(
                    self._async_probe_record(record),
                    f"{DOMAIN} probe {self._node.name}",
                )
            return
        self._apply_status(status)
        self.async_write_ha_state()

    async def _async_probe_record(self, record: int) -> None:
        """Ask for one record; a failed write is only logged, as for any probe."""
        try:
            await self._link.async_probe_status(self._node.address, record)
        except HomeAssistantError as err:
            _LOGGER.debug("record probe for %s failed: %s", self._node.name, err)

    # derives-from: PW-07 @285f8b8b60
    # derives-from: RB-10 @f671c98ed2
    # derives-from: RB-11 @f2ffe05ab7
    # derives-from: RB-16 @678520a107
    # derives-from: ST-09 @bd6bfb9617
    # derives-from: FX-05 @9cdb501975
    def _apply_status(self, status: StatusResponse) -> None:
        """Write one polled record onto the entity.

        Colour temperature is taken only with ``poll_cct`` on: some lights'
        record does not follow a panel change, stale or constant (RB-16).
        """
        if self._poll_brightness:
            if not self._power_commands:
                # Off is brightness 0 in this mode, so the level tells on from
                # off -- including a change made at the light's own panel, on
                # the families that report one (ST-09).
                self._set_on(status.brightness > 0)
            if status.brightness:
                # Kept while off, so turning on returns to the last level.
                self._attr_brightness = value_to_brightness(
                    BRIGHTNESS_SCALE, status.brightness
                )
                self._data.brightness_pct[self._node.address] = self._brightness_pct()
        if status.sub_command == SUB_STATUS_CCT:
            # In gel mode the colour-temperature record is the last one before
            # the gel, not the light's state.
            if self._attr_color_mode is ColorMode.COLOR_TEMP and self._gel is None:
                if status.cct is not None and self._poll_cct:
                    self._attr_color_temp_kelvin = self._clamp_kelvin(status.cct)
                if self._effect_readback:
                    # The MCU last wrote a colour-temperature frame, so no
                    # effect is running -- one may have been ended at the panel.
                    self._set_effect(None)
        elif status.sub_command == SUB_STATUS_EFFECT and self._effect_readback:
            effect = next(
                (e for e in self._effects if e.symbol == status.effect), None
            )
            if effect is not None:
                gear_changed = (
                    self._data.effect_speeds.get(self._node.address) != status.extra
                )
                self._data.effect_speeds[self._node.address] = status.extra
                # The light runs an effect, so it is not in gel mode (ST-04).
                self._leave_gel()
                if effect.label != self._attr_effect:
                    self._set_effect(effect.label)
                elif gear_changed:
                    # Same effect, new gear: the gear control follows it.
                    async_dispatcher_send(
                        self.hass,
                        SIGNAL_EFFECT_CHANGED.format(node_id=self._attr_unique_id),
                    )

    # derives-from: FX-05 @9cdb501975
    # derives-from: ST-08 @985732b5ab
    @property
    def _effect_readback(self) -> bool:
        """Whether this model's effect record can be read.

        Checked on the older ``0xF3`` frame (FX-05). The newer ``0xF7`` models
        never write ``A3`` -- their effect record is ``A7`` -- so on those it is
        not read at all (ST-08).
        """
        return bool(self._effects) and self._node.capabilities.effect_version == 0

    # derives-from: RB-05 @e43ecad1bf
    # derives-from: ST-08 @985732b5ab
    def _mode_record(self) -> int | None:
        """The record that holds this light's current mode, if one is read.

        ``A0`` for colour temperature and ``A3`` for an older-frame effect
        (RB-05); the other modes' records are family-specific (ST-08) and not
        decoded.
        """
        if self._attr_effect is not None:
            return SUB_STATUS_EFFECT if self._effect_readback else None
        if self._gel is not None:
            return None
        if self._attr_color_mode is ColorMode.COLOR_TEMP:
            return SUB_STATUS_CCT
        return None

    def _set_effect(self, label: str | None) -> None:
        if label == self._attr_effect:
            return
        self._attr_effect = label
        self._data.current_effect[self._node.address] = label
        async_dispatcher_send(
            self.hass, SIGNAL_EFFECT_CHANGED.format(node_id=self._attr_unique_id)
        )

    def _clamp_kelvin(self, kelvin: int) -> int:
        """Clamp a colour temperature into the range currently selected."""
        return max(
            self.min_color_temp_kelvin, min(self.max_color_temp_kelvin, kelvin)
        )

    # derives-from: PW-07 @285f8b8b60
    # derives-from: ST-01 @3b35c3299b
    # derives-from: ST-04 @c486a9f28f
    # derives-from: RB-10 @f671c98ed2
    # derives-from: PW-05 @83da0ab41e
    async def async_turn_off(self, **kwargs: Any) -> None:
        """Turn the light off.

        By default this sends the current mode at 0 % brightness, which a poll
        can see (PW-07) where no record carries power (RB-10). Exactly 0, so
        the tenths byte is 0 too, as off needs on the lights that add it
        (PW-07). Sending the
        current mode's own command -- the gel in gel mode -- keeps the light
        in that mode (ST-04), and the one brightness it keeps is what turning
        on restores (ST-01). With
        power commands chosen it sends ``FE 01`` instead, and the entity's off
        state then stops the colour and effect callbacks from sending while
        the light is meant to be off (PW-05).
        """
        self._link.note_command(self._node.address)
        if self._power_commands:
            await self._async_power_off()
        elif (gel := self._gel) is not None:
            await self._data.async_send_color_chip(self._node, gel, 0)
        elif self._attr_effect is not None:
            await self._async_send_effect(0)
        else:
            await self._async_send_color(0)
        if not self._power_commands:
            # Off at 0 %, which the light saves: after a power cut it is dark.
            self._off_by_power_command = False
        self._set_on(False)
        self.async_write_ha_state()




