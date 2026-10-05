"""Number controls for Godox lights: effect speed, and green/magenta tint.

Both are things the vendor app puts on the same screen as brightness but Home
Assistant's light platform has no attribute for. Both restore their last value
across restarts; the effect gear is also read back on models with the older
effect frame (FX-05). Tint is in the ``A0`` record on several families, at
family-specific offsets (ST-08), which this integration does not decode.

Effect speed
------------

The vendor protocol carries an effect's speed in the third data byte of the
``0xF3`` command, alongside the effect symbol and brightness. Home Assistant's
light platform has no concept of effect speed, so it is a separate `number`
entity: set the speed, then pick an effect, and the light runs it at that speed.

Only models with at least one multi-speed effect get the control. How many
steps an effect offers is per-effect (the catalogue calls it ``gear``), so the
entity's maximum is the highest any of the model's effects accepts. The light
does **not** clamp a speed above what the running effect supports: on the older
frame the speed indexes one flat table, so Flash Light at speed 3 runs Lightning
(FX-04). The light entity therefore clamps it to the effect's own range.

Effects differ in how many speeds they accept -- most take none at all -- so the
entity publishes the ones that respond to it as attributes. Without that the
slider looks broken on the majority of effects, which simply ignore it.

On older-frame (``F3``) models on the SH79F6442P the running effect's gear is
reported in record ``A3`` (FX-05), and a poll writes it back here; on the newer
frame the effect record is ``A7`` (ST-08), which is not read, and the control
shows what was last set.
"""

# derives-from: FX-04 @bb4ef761d4
# derives-from: FX-05 @9cdb501975
# derives-from: ST-08 @985732b5ab

from __future__ import annotations

from homeassistant.components.number import NumberEntity, NumberMode
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import (
    async_dispatcher_connect,
    async_dispatcher_send,
)
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.restore_state import RestoreEntity

from .const import (
    SIGNAL_EFFECT_CHANGED,
    SIGNAL_EFFECT_SPEED_CHANGED,
    SIGNAL_TINT_CHANGED,
    SIGNAL_XY_CHANGED,
)
from .models import GodoxConfigEntry, GodoxNode, GodoxRuntimeData, node_device_info

PARALLEL_UPDATES = 1


async def async_setup_entry(
    hass: HomeAssistant,
    entry: GodoxConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Create the number controls each node's model actually has."""
    data = entry.runtime_data
    entry_address = entry.unique_id or entry.data[CONF_ADDRESS]
    entities: list[NumberEntity] = []
    for node in data.nodes:
        if node.capabilities.max_effect_speed > 0:
            entities.append(GodoxEffectSpeedNumber(data, node, entry_address))
        if node.capabilities.has_tint:
            entities.append(GodoxTintNumber(data, node, entry_address))
        if node.use_xy and node.capabilities.supports_xy:
            entities.append(GodoxChromaticityNumber(data, node, entry_address, axis="x"))
            entities.append(GodoxChromaticityNumber(data, node, entry_address, axis="y"))
    async_add_entities(data.provide(entities))


class GodoxEffectSpeedNumber(NumberEntity, RestoreEntity):
    """Which gear an effect runs at.

    The value is the effect's gear index -- what the catalogue calls ``gear`` --
    not a slow-to-fast speed. The firmware decides what each gear looks like, and
    the catalogue gives only a count, so the numbers carry no guaranteed
    direction; the control is named "Effect gear" to say so.
    """

    _attr_has_entity_name = True
    _attr_translation_key = "effect_gear"
    _attr_assumed_state = True
    _attr_mode = NumberMode.SLIDER
    _attr_native_min_value = 0
    _attr_native_step = 1

    def __init__(
        self, data: GodoxRuntimeData, node: GodoxNode, entry_address: str
    ) -> None:
        """Initialize the effect-speed control."""
        self._data = data
        self._node = node
        # Unset on the newer frame shows as unknown: the light is then sent the
        # vendor app's own starting speed, which differs per effect.
        self._attr_native_value = data.effect_speeds.get(
            node.address, None if node.capabilities.effect_version == 1 else 0
        )
        node_id = f"{entry_address}_{node.address:04x}"
        # The light entity's unique id, which keys the effect-changed signal.
        self._light_unique_id = node_id
        self._attr_unique_id = f"{node_id}_effect_gear"
        self._attr_device_info = node_device_info(data.link, node, entry_address)

    @property
    def native_max_value(self) -> float:
        """The number of gears the *running* effect accepts.

        Each effect has its own count -- often one, meaning the gear is
        ignored -- so a fixed maximum taken from the model as a whole tells the
        user nothing about the effect they just chose. Following the running
        effect makes the control describe itself: the slider collapses to a
        single position on an effect that has one gear, and widens on one with
        more. Falls back to the model's widest before any effect is chosen.
        """
        running = self._data.current_effect.get(self._node.address)
        if running:
            effect = self._node.capabilities.effect_by_name(running)
            if effect is not None:
                return effect.speed_max
        return self._node.capabilities.max_effect_speed

    async def async_added_to_hass(self) -> None:
        """Restore the last speed, and follow the light's effect changes."""
        await super().async_added_to_hass()
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass,
                SIGNAL_EFFECT_CHANGED.format(node_id=self._light_unique_id),
                self._effect_changed,
            )
        )
        await self._restore()

    @callback
    def _effect_changed(self) -> None:
        """Re-publish, so the slider's range and value match the light.

        The gear is taken from the shared value, which a poll writes back on
        the older frame (FX-05). The range can shrink -- switching from a
        three-speed effect to a one-speed one -- and a value left above the new
        maximum renders as a slider pushed past its own end. Clamp it, and
        record the clamp so the next effect command sends what the control is
        showing.
        """
        if (stored := self._data.effect_speeds.get(self._node.address)) is not None:
            self._attr_native_value = stored
        ceiling = self.native_max_value
        if self._attr_native_value is not None and self._attr_native_value > ceiling:
            self._attr_native_value = ceiling
            self._data.effect_speeds[self._node.address] = int(ceiling)
        self.async_write_ha_state()

    @property
    def extra_state_attributes(self) -> dict[str, object]:
        """Which of this model's effects the gear actually applies to.

        Godox gives each effect its own number of gears and most have one, so a
        single slider cannot describe the model on its own. Listing the
        responsive effects here is what makes it usable: pick one of these to
        have the gear matter.
        """
        responsive = {
            effect.name: effect.speed_max + 1
            for effect in self._node.capabilities.effects
            if effect.speed_max > 0
        }
        return {
            "applies_to_effects": sorted(responsive),
            "gears_per_effect": responsive,
            "ignored_by_other_effects": True,
        }

    async def _restore(self) -> None:
        """Restore the last speed across a restart."""
        if (last_state := await self.async_get_last_state()) is None:
            return
        try:
            restored = int(float(last_state.state))
        except (TypeError, ValueError):
            return
        # native_max_value is a property here (it follows the running effect);
        # this class never sets the _attr_native_max_value backing field, and a
        # bare read of it raises AttributeError on Home Assistant versions that
        # do not default it on the base class.
        if 0 <= restored <= self.native_max_value:
            self._attr_native_value = restored
            self._data.effect_speeds[self._node.address] = restored

    async def async_set_native_value(self, value: float) -> None:
        """Record the speed and ask the light to apply it to a running effect."""
        speed = int(value)
        self._data.effect_speeds[self._node.address] = speed
        self._attr_native_value = speed
        self.async_write_ha_state()
        # Like tint, speed rides the effect frame, so signal the light to re-send
        # its running effect rather than reconstruct the frame here. When no
        # effect is running the light ignores it and the value is used next time.
        await self._data.async_tell_light(self._node.address, SIGNAL_EFFECT_SPEED_CHANGED)


# derives-from: ST-08 @985732b5ab
class GodoxTintNumber(NumberEntity, RestoreEntity):
    """Green/magenta tint applied alongside colour temperature.

    The ``0xF0`` command carries a tint field next to brightness and colour
    temperature, and many models have a range for it, either +/-100 or +/-50. Home Assistant's light platform has no tint
    attribute, so this sets the value the light's next colour-temperature
    command will carry. Negative is green, positive magenta, matching both the
    wire encoding and the vendor app's own slider.

    Setting it asks the light to re-send its colour-temperature command, so the
    slider takes effect immediately the way the app's does; when the light is
    off the value is simply recorded for the next command.
    """

    _attr_has_entity_name = True
    _attr_translation_key = "tint"
    _attr_assumed_state = True
    _attr_mode = NumberMode.SLIDER
    _attr_native_step = 1

    def __init__(
        self, data: GodoxRuntimeData, node: GodoxNode, entry_address: str
    ) -> None:
        """Initialize the tint control over this model's own range."""
        self._data = data
        self._node = node
        caps = node.capabilities
        self._attr_native_min_value = caps.gm_min
        self._attr_native_max_value = caps.gm_max
        self._attr_native_value = data.tints.get(node.address, 0)
        node_id = f"{entry_address}_{node.address:04x}"
        # The light entity's unique id, which keys the tint-changed signal.
        self._light_unique_id = node_id
        self._attr_unique_id = f"{node_id}_tint"
        self._attr_device_info = node_device_info(data.link, node, entry_address)

    async def async_added_to_hass(self) -> None:
        """Restore the last tint, since this integration does not read it back."""
        await super().async_added_to_hass()
        if (last_state := await self.async_get_last_state()) is None:
            return
        try:
            restored = int(float(last_state.state))
        except (TypeError, ValueError):
            return
        if self._attr_native_min_value <= restored <= self._attr_native_max_value:
            self._attr_native_value = restored
            self._data.tints[self._node.address] = restored

    async def async_set_native_value(self, value: float) -> None:
        """Record the tint and ask the light to apply it.

        Tint has no command of its own; it rides the colour-temperature frame.
        Rather than reconstruct that frame here -- which would mean finding the
        light entity and reading its attributes back out of the state machine
        -- the light is signalled and re-sends its own current state.
        """
        tint = int(value)
        self._data.tints[self._node.address] = tint
        self._attr_native_value = tint
        self.async_write_ha_state()
        await self._data.async_tell_light(self._node.address, SIGNAL_TINT_CHANGED)


class GodoxChromaticityNumber(NumberEntity, RestoreEntity):
    """One CIE 1931 chromaticity coordinate.

    These exist only when the entry opts into xy colour, and they are the
    reason that option is worth having: Home Assistant's frontend has a colour
    wheel but no way to type a coordinate, so without a pair of sliders the xy
    command is reachable only from a scripted service call.

    The two coordinates travel in one frame, so a slider does not send on its
    own -- it records its half and signals the light, which sends the pair. The
    light is also what holds the authoritative value; these follow it, so
    turning the colour wheel moves them too.
    """

    _attr_has_entity_name = True
    _attr_assumed_state = True
    _attr_mode = NumberMode.BOX
    _attr_native_min_value = 0.0
    _attr_native_max_value = 1.0
    #: The wire carries ten-thousandths, so finer steps than this are discarded
    #: by :func:`godox_mesh_bt.protocol.build_xy_command` anyway.
    _attr_native_step = 0.0001

    #: Neutral white (D65), which is where the vendor app's xy screen opens.
    _DEFAULT = {"x": 0.3127, "y": 0.3290}

    def __init__(
        self,
        data: GodoxRuntimeData,
        node: GodoxNode,
        entry_address: str,
        *,
        axis: str,
    ) -> None:
        """Initialize one coordinate control."""
        self._data = data
        self._node = node
        self._axis = axis
        self._attr_translation_key = f"xy_{axis}"
        self._attr_native_value = self._DEFAULT[axis]
        node_id = f"{entry_address}_{node.address:04x}"
        self._light_unique_id = node_id
        self._attr_unique_id = f"{node_id}_xy_{axis}"
        self._attr_device_info = node_device_info(data.link, node, entry_address)

    def _pair(self) -> tuple[float, float]:
        """The node's current coordinates, defaulting to neutral white."""
        return self._data.xy.get(
            self._node.address, (self._DEFAULT["x"], self._DEFAULT["y"])
        )

    @property
    def native_value(self) -> float:
        """Follow the light, so the colour wheel moves these too."""
        x, y = self._pair()
        return x if self._axis == "x" else y

    async def async_added_to_hass(self) -> None:
        """Seed the shared pair, and re-publish when the other half moves."""
        await super().async_added_to_hass()
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass,
                SIGNAL_XY_CHANGED.format(node_id=self._light_unique_id),
                self._coordinate_changed,
            )
        )
        if (last_state := await self.async_get_last_state()) is None:
            return
        try:
            restored = float(last_state.state)
        except (TypeError, ValueError):
            return
        if not 0.0 <= restored <= 1.0:
            return
        x, y = self._pair()
        self._data.xy[self._node.address] = (
            (restored, y) if self._axis == "x" else (x, restored)
        )

    @callback
    def _coordinate_changed(self) -> None:
        """Re-publish, so both sliders agree after either one moves."""
        self.async_write_ha_state()

    async def async_set_native_value(self, value: float) -> None:
        """Record this coordinate and ask the light to send the pair."""
        x, y = self._pair()
        self._data.xy[self._node.address] = (
            (value, y) if self._axis == "x" else (x, value)
        )
        self.async_write_ha_state()
        # The other slider follows by the signal; the light is handed the pair.
        async_dispatcher_send(
            self.hass, SIGNAL_XY_CHANGED.format(node_id=self._light_unique_id)
        )
        await self._data.async_tell_light(self._node.address, SIGNAL_XY_CHANGED)
