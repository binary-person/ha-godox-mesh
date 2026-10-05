"""A light switched off with the power command, after a power cut.

``FE 01`` sets a flag the light never saves (ST-05), so a light switched off
that way comes back on when mains power returns -- in its saved state (ST-07)
-- on every family whose firmware boots on. A power cut is seen only as the
light going unavailable (repeated unanswered polls) and then answering again,
so when a light Home Assistant shows off by the power command becomes
available again, it is shown on, where its firmware boots on
(``boots_on`` in the capability table, from mcu-families.json). Not after a
0 % off, which the light saves: it comes back on but dark. Not where the
family is unknown, nor on a model that waits for its power key.
"""

# derives-from: ST-05 @a965c71b40
# derives-from: ST-07 @531cf2b509

from __future__ import annotations

import dataclasses
from datetime import timedelta
from unittest.mock import patch

import pytest
from custom_components.godox_mesh._lib.protocol import (
    build_v2_command,
    parse_status_response,
)
from custom_components.godox_mesh.capabilities import capabilities_for_radio_id
from custom_components.godox_mesh.const import (
    CONF_MESH,
    CONF_NODE_ADDRESS,
    CONF_NODES,
    CONF_POLL_INTERVAL,
    CONF_POWER_COMMANDS,
    CONF_RADIO_ID,
    CONF_READBACK,
    DOMAIN,
)
from custom_components.godox_mesh.models import GodoxNode
from homeassistant.components.light import ATTR_BRIGHTNESS
from homeassistant.const import (
    ATTR_ENTITY_ID,
    CONF_ADDRESS,
    CONF_NAME,
    STATE_OFF,
    STATE_ON,
    STATE_UNAVAILABLE,
)
from homeassistant.core import HomeAssistant, State
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
    mock_restore_cache,
    mock_restore_cache_with_extra_data,
)

from tests_ha.conftest import ADDRESS, MESH_STATE, ProbeAnswers

BLE_PATH = "custom_components.godox_mesh.bluetooth.async_ble_device_from_address"
LIGHT = "light.key"
MODEL = "003F"
#: Record A0 at brightness 0 and 5600 K: what a light saved dark reports.
DARK = parse_status_response(build_v2_command(0xA0, 0xF0, bytes([0, 0x38, 0, 0xFF, 0xFF])))


@pytest.fixture(name="boots_on")
def boots_on_fixture(request):
    """MODEL's capabilities with ``boots_on`` set to the parameter."""
    caps = dataclasses.replace(capabilities_for_radio_id(MODEL), boots_on=request.param)
    with patch.object(GodoxNode, "capabilities", property(lambda _node: caps)):
        yield request.param


def _node(*, power_commands: bool) -> dict:
    return {
        CONF_NODE_ADDRESS: 2,
        CONF_NAME: "Key",
        CONF_RADIO_ID: MODEL,
        CONF_READBACK: True,
        CONF_POLL_INTERVAL: 10,
        CONF_POWER_COMMANDS: power_commands,
    }


async def _setup(hass: HomeAssistant, *, power_commands: bool) -> None:
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Key",
        unique_id=ADDRESS,
        data={CONF_ADDRESS: ADDRESS, CONF_MESH: dict(MESH_STATE)},
        options={CONF_NODES: [_node(power_commands=power_commands)]},
    )
    entry.add_to_hass(hass)
    with patch(BLE_PATH, return_value=object()):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()


async def _power_cut(hass: HomeAssistant, light: ProbeAnswers) -> None:
    """Three silent polls (unavailable), then the light answers again.

    The first tick accounts for the last answered probe and sends the first
    silent one.
    """
    reply, light.reply = light.reply, None
    for i in range(1, 5):
        async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=11 * i))
        await hass.async_block_till_done()
    assert hass.states.get(LIGHT).state == STATE_UNAVAILABLE
    light.reply = reply
    # A reply inside the command guard is dropped but still heard, and the
    # next tick counts it.
    for seconds in (200, 211):
        async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=seconds))
        await hass.async_block_till_done()
    assert hass.states.get(LIGHT).state != STATE_UNAVAILABLE


async def _turn_off(hass: HomeAssistant) -> None:
    await hass.services.async_call(
        "light", "turn_off", {ATTR_ENTITY_ID: LIGHT}, blocking=True
    )
    assert hass.states.get(LIGHT).state == STATE_OFF


@pytest.mark.usefixtures("fake_ble")
@pytest.mark.parametrize("boots_on", [True], indirect=True)
async def test_a_light_off_by_the_power_command_shows_on_after_a_power_cut(
    hass: HomeAssistant, boots_on
) -> None:
    """The flag is lost with the power, and the firmware boots on (ST-05)."""
    mock_restore_cache(hass, [State(LIGHT, STATE_ON, {ATTR_BRIGHTNESS: 128})])
    light = ProbeAnswers(DARK)
    with light.patch():
        await _setup(hass, power_commands=True)
        await _turn_off(hass)
        await _power_cut(hass, light)
    state = hass.states.get(LIGHT)
    assert state.state == STATE_ON
    # In its saved state (ST-07): the brightness Home Assistant last sent.
    assert state.attributes[ATTR_BRIGHTNESS] == 128


@pytest.mark.usefixtures("fake_ble")
@pytest.mark.parametrize("boots_on", [True], indirect=True)
async def test_a_light_off_at_zero_percent_stays_off_after_a_power_cut(
    hass: HomeAssistant, boots_on
) -> None:
    """0 % is saved, so the light comes back on but dark: still off."""
    mock_restore_cache(hass, [State(LIGHT, STATE_ON, {ATTR_BRIGHTNESS: 128})])
    light = ProbeAnswers(DARK)
    with light.patch():
        await _setup(hass, power_commands=False)
        await _turn_off(hass)
        await _power_cut(hass, light)
    assert hass.states.get(LIGHT).state == STATE_OFF


@pytest.mark.usefixtures("fake_ble")
@pytest.mark.parametrize("boots_on", [None, False], indirect=True)
async def test_a_light_that_may_not_boot_on_is_left_off(
    hass: HomeAssistant, boots_on
) -> None:
    """Unknown family (None), or a model that waits for its power key (False)."""
    mock_restore_cache(hass, [State(LIGHT, STATE_ON, {ATTR_BRIGHTNESS: 128})])
    light = ProbeAnswers(DARK)
    with light.patch():
        await _setup(hass, power_commands=True)
        await _turn_off(hass)
        await _power_cut(hass, light)
    assert hass.states.get(LIGHT).state == STATE_OFF


@pytest.mark.usefixtures("fake_ble")
@pytest.mark.parametrize("boots_on", [True], indirect=True)
async def test_a_light_that_stays_available_stays_off(
    hass: HomeAssistant, boots_on
) -> None:
    mock_restore_cache(hass, [State(LIGHT, STATE_ON, {ATTR_BRIGHTNESS: 128})])
    light = ProbeAnswers(DARK)
    with light.patch():
        await _setup(hass, power_commands=True)
        await _turn_off(hass)
        for i in range(1, 5):
            async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=11 * i))
            await hass.async_block_till_done()
    assert hass.states.get(LIGHT).state == STATE_OFF


@pytest.mark.usefixtures("fake_ble")
@pytest.mark.parametrize("boots_on", [True], indirect=True)
async def test_how_it_was_switched_off_survives_a_restart(
    hass: HomeAssistant, boots_on
) -> None:
    """Restored off by the power command: a power cut after the restart shows it on."""
    mock_restore_cache_with_extra_data(
        hass,
        [(State(LIGHT, STATE_OFF, {ATTR_BRIGHTNESS: 128}), {"off_by_power_command": True})],
    )
    light = ProbeAnswers(DARK)
    with light.patch():
        await _setup(hass, power_commands=True)
        assert hass.states.get(LIGHT).state == STATE_OFF
        await _power_cut(hass, light)
    assert hass.states.get(LIGHT).state == STATE_ON


@pytest.mark.usefixtures("fake_ble")
@pytest.mark.parametrize("boots_on", [True], indirect=True)
async def test_a_restored_zero_percent_off_stays_off(hass: HomeAssistant, boots_on) -> None:
    mock_restore_cache_with_extra_data(
        hass,
        [(State(LIGHT, STATE_OFF, {ATTR_BRIGHTNESS: 128}), {"off_by_power_command": False})],
    )
    light = ProbeAnswers(DARK)
    with light.patch():
        await _setup(hass, power_commands=True)
        await _power_cut(hass, light)
    assert hass.states.get(LIGHT).state == STATE_OFF
