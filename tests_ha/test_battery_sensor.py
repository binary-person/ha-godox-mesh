"""Battery sensor: its own reading option, on by default for battery-powered models."""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest
from custom_components.godox_mesh.const import (
    CONF_MESH,
    CONF_NODE_ADDRESS,
    CONF_NODES,
    CONF_RADIO_ID,
    CONF_BATTERY_INTERVAL,
    CONF_READ_BATTERY,
    CONF_READBACK,
    DOMAIN,
)
from custom_components.godox_mesh.mesh import GodoxMeshLink
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from homeassistant.core import HomeAssistant

from pytest_homeassistant_custom_component.common import MockConfigEntry

from tests_ha.conftest import ADDRESS, MESH_STATE

BLE_PATH = "custom_components.godox_mesh.bluetooth.async_ble_device_from_address"


def _entry(readback: bool, radio_id: str, **node_settings) -> MockConfigEntry:
    return MockConfigEntry(
        domain=DOMAIN,
        title="Light",
        unique_id=ADDRESS,
        data={CONF_ADDRESS: ADDRESS, CONF_MESH: dict(MESH_STATE)},
        options={
            CONF_NODES: [
                {
                    CONF_NODE_ADDRESS: 2,
                    CONF_NAME: "Light",
                    CONF_RADIO_ID: radio_id,
                    **node_settings,
                }
            ],
            CONF_READBACK: readback,
        },
    )


async def _setup(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    entry.add_to_hass(hass)
    with patch(BLE_PATH, return_value=object()):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()


@pytest.mark.usefixtures("fake_ble")
async def test_battery_is_read_without_state_readback(hass: HomeAssistant) -> None:
    """Battery reading is its own option, on by default for a battery model."""
    with patch.object(
        GodoxMeshLink, "async_request_battery", AsyncMock(return_value=41)
    ):
        await _setup(hass, _entry(readback=False, radio_id="0089"))  # MA5R
        assert hass.states.get("sensor.light_battery").state == "41"


@pytest.mark.usefixtures("fake_ble")
async def test_no_battery_sensor_when_battery_reading_is_off(hass: HomeAssistant) -> None:
    await _setup(hass, _entry(readback=True, radio_id="0089", **{CONF_READ_BATTERY: False}))
    assert hass.states.get("sensor.light_battery") is None


@pytest.mark.usefixtures("fake_ble")
async def test_no_battery_sensor_for_mains_model(hass: HomeAssistant) -> None:
    """A mains model gets no battery sensor even with readback on."""
    await _setup(hass, _entry(readback=True, radio_id="003F"))  # SL200III Bi, mains
    assert hass.states.get("sensor.light_battery") is None


@pytest.mark.usefixtures("fake_ble")
async def test_battery_sensor_reports_charge(hass: HomeAssistant) -> None:
    """A battery model with readback on gets a sensor that polls the light."""
    with patch.object(
        GodoxMeshLink, "async_request_battery", AsyncMock(return_value=73)
    ):
        await _setup(hass, _entry(readback=True, radio_id="0089"))  # MA5R
        state = hass.states.get("sensor.light_battery")
        assert state is not None
        assert state.state == "73"
        assert state.attributes["device_class"] == "battery"


@pytest.mark.usefixtures("fake_ble")
async def test_battery_sensor_unavailable_when_light_does_not_answer(
    hass: HomeAssistant,
) -> None:
    """A light that does not answer (unreachable) is not fatal."""
    from homeassistant.exceptions import HomeAssistantError

    with patch.object(
        GodoxMeshLink,
        "async_request_battery",
        AsyncMock(side_effect=HomeAssistantError("no answer")),
    ):
        await _setup(hass, _entry(readback=True, radio_id="0089"))
        state = hass.states.get("sensor.light_battery")
        assert state is not None
        assert state.state in ("unknown", "unavailable")


@pytest.mark.parametrize(("configured", "interval"), [({}, 60), ({CONF_BATTERY_INTERVAL: 120}, 120)])
@pytest.mark.usefixtures("fake_ble")
async def test_battery_is_polled_at_its_interval(
    hass: HomeAssistant, configured: dict, interval: int
) -> None:
    """Every 60 s by default, or as configured per light."""
    from datetime import timedelta

    from homeassistant.util import dt as dt_util
    from pytest_homeassistant_custom_component.common import async_fire_time_changed

    request = AsyncMock(return_value=50)
    with patch.object(GodoxMeshLink, "async_request_battery", request):
        await _setup(hass, _entry(readback=False, radio_id="0089", **configured))
        first = request.await_count
        async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=interval - 5))
        await hass.async_block_till_done()
        assert request.await_count == first
        async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=interval + 1))
        await hass.async_block_till_done()
        assert request.await_count == first + 1


@pytest.mark.usefixtures("fake_ble")
async def test_battery_polls_alone_keep_the_light_s_availability(
    hass: HomeAssistant,
) -> None:
    """With only battery reading on, three unanswered battery polls mark the light unavailable."""
    from datetime import timedelta

    from homeassistant.exceptions import HomeAssistantError
    from homeassistant.util import dt as dt_util
    from pytest_homeassistant_custom_component.common import async_fire_time_changed

    request = AsyncMock(side_effect=HomeAssistantError("no answer"))
    with patch.object(GodoxMeshLink, "async_request_battery", request):
        await _setup(hass, _entry(readback=False, radio_id="0089"))
        now = dt_util.utcnow()
        for tick in range(1, 3):
            async_fire_time_changed(hass, now + timedelta(seconds=61 * tick))
            await hass.async_block_till_done()
        assert hass.states.get("light.light").state == "unavailable"
        request.side_effect = None
        request.return_value = 80
        async_fire_time_changed(hass, now + timedelta(seconds=61 * 3))
        await hass.async_block_till_done()
        assert hass.states.get("light.light").state != "unavailable"


@pytest.mark.usefixtures("fake_ble")
async def test_with_no_reading_on_a_light_is_never_marked_unavailable(
    hass: HomeAssistant,
) -> None:
    await _setup(hass, _entry(readback=False, radio_id="003F"))  # mains, no battery
    assert hass.states.get("light.light").state != "unavailable"


@pytest.mark.usefixtures("fake_ble")
async def test_one_missed_battery_reply_keeps_the_last_charge(hass: HomeAssistant) -> None:
    """The light stays available until several misses; so does its charge."""
    from datetime import timedelta

    from homeassistant.exceptions import HomeAssistantError
    from homeassistant.util import dt as dt_util
    from pytest_homeassistant_custom_component.common import async_fire_time_changed

    battery = AsyncMock(return_value=41)
    with patch.object(GodoxMeshLink, "async_request_battery", battery):
        await _setup(hass, _entry(readback=False, radio_id="0089"))
        battery.side_effect = HomeAssistantError("no answer")
        async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=61))
        await hass.async_block_till_done()
        assert battery.await_count == 2
    assert hass.states.get("sensor.light_battery").state == "41"


@pytest.mark.usefixtures("fake_ble")
async def test_the_battery_charge_is_restored_across_a_restart(hass: HomeAssistant) -> None:
    from homeassistant.exceptions import HomeAssistantError
    from homeassistant.core import State
    from pytest_homeassistant_custom_component.common import (
        mock_restore_cache_with_extra_data,
    )

    mock_restore_cache_with_extra_data(
        hass,
        [(State("sensor.light_battery", "57"),
          {"native_value": 57, "native_unit_of_measurement": "%"})],
    )
    with patch.object(
        GodoxMeshLink, "async_request_battery",
        AsyncMock(side_effect=HomeAssistantError("no answer")),
    ):
        await _setup(hass, _entry(readback=False, radio_id="0089"))
    assert hass.states.get("sensor.light_battery").state == "57"


@pytest.mark.usefixtures("fake_ble")
async def test_the_battery_is_a_diagnostic(hass: HomeAssistant) -> None:
    from homeassistant.helpers import entity_registry as er

    with patch.object(GodoxMeshLink, "async_request_battery", AsyncMock(return_value=41)):
        await _setup(hass, _entry(readback=False, radio_id="0089"))
    assert er.async_get(hass).async_get("sensor.light_battery").entity_category == "diagnostic"
