"""Battery sensor for battery-powered Godox lights.

Godox does not implement the standard Bluetooth Mesh battery model, so charge
comes over their vendor protocol, from the same family of status records as
brightness. It answers on **stock** firmware -- no patch is involved. The sensor
is created for a battery-powered model when its battery reading is on (the
default), independently of state readback.
"""

from __future__ import annotations

from datetime import timedelta

from homeassistant.components.sensor import (
    RestoreSensor,
    SensorDeviceClass,
    SensorStateClass,
)
from homeassistant.const import CONF_ADDRESS, PERCENTAGE, EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.event import async_track_time_interval

from .const import (
    MAX_BATTERY_INTERVAL,
    MIN_BATTERY_INTERVAL,
    SIGNAL_AVAILABILITY_CHANGED,
)
from .models import GodoxConfigEntry, GodoxNode, GodoxRuntimeData, node_device_info

PARALLEL_UPDATES = 1


async def async_setup_entry(
    hass: HomeAssistant,
    entry: GodoxConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Create a battery sensor for each battery node with battery reading on."""
    data = entry.runtime_data
    entry_address = entry.unique_id or entry.data[CONF_ADDRESS]
    async_add_entities(
        data.provide(
            GodoxBatterySensor(data, node, entry_address)
            for node in data.nodes
            if node.read_battery and node.capabilities.has_battery
        )
    )


class GodoxBatterySensor(RestoreSensor):
    """Battery charge of a Godox light, polled over the vendor protocol."""

    _attr_has_entity_name = True
    _attr_device_class = SensorDeviceClass.BATTERY
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = PERCENTAGE
    _attr_should_poll = False
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(
        self, data: GodoxRuntimeData, node: GodoxNode, entry_address: str
    ) -> None:
        """Initialize the battery sensor."""
        self._data = data
        self._link = link = data.link
        self._node = node
        node_id = f"{entry_address}_{node.address:04x}"
        self._node_id = node_id
        self._attr_unique_id = f"{node_id}_battery"
        self._attr_device_info = node_device_info(link, node, entry_address)

    @property
    def available(self) -> bool:
        """Unavailable with the light: after repeated unanswered polls."""
        return self._data.available(self._node.address)

    async def async_added_to_hass(self) -> None:
        """Restore the last charge, read it, then poll on the light's own interval.

        The first read is not awaited, so an unreachable light does not hold up
        setup.
        """
        await super().async_added_to_hass()
        if (last := await self.async_get_last_sensor_data()) is not None:
            self._attr_native_value = last.native_value
        self.hass.async_create_task(self._async_timed_update())
        interval = max(
            MIN_BATTERY_INTERVAL, min(MAX_BATTERY_INTERVAL, self._node.battery_interval)
        )
        self.async_on_remove(
            async_track_time_interval(
                self.hass, self._async_timed_update, timedelta(seconds=interval)
            )
        )
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass,
                SIGNAL_AVAILABILITY_CHANGED.format(node_id=self._node_id),
                self.async_write_ha_state,
            )
        )

    async def _async_timed_update(self, _now: object = None) -> None:
        await self.async_update()
        self.async_write_ha_state()

    # derives-from: ST-08 @985732b5ab
    # derives-from: docs/firmware/bt-chip.md#41-fd-01-record-read-0x2fbe @fa041b3fb6
    async def async_update(self) -> None:
        """Poll the light for its battery charge.

        The Bluetooth chip answers from its record, so a model without a
        battery answers too, with the chip's boot record, 100 %. A light that
        does not answer at all -- one momentarily unreachable -- keeps the last
        charge rather than raising, and counts towards the light's
        availability like an unanswered state probe; once that marks the light
        unavailable, so is this.
        """
        try:
            self._attr_native_value = await self._link.async_request_battery(
                self._node.address
            )
        except HomeAssistantError:
            self._data.note_poll(self.hass, self._node_id, self._node.address, False)
        else:
            self._data.note_poll(self.hass, self._node_id, self._node.address, True)
