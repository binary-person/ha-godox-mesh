"""Controls whose value rides the light's own frame: tint, x/y, gear, curve, range.

Their entity does not build that frame; it hands the change to the light entity,
which re-sends its state. That hand-over is awaited, so a send that fails fails
the control's service call, as a brightness change does, rather than being lost
in a background task. A change made while the light is off is kept for the
next turn-on.
"""

from __future__ import annotations

from unittest.mock import patch

import pytest
from custom_components.godox_mesh._lib import GodoxController
from custom_components.godox_mesh._lib.protocol import build_xy_command
from custom_components.godox_mesh.const import (
    CONF_MESH,
    CONF_NODE_ADDRESS,
    CONF_NODES,
    CONF_RADIO_ID,
    CONF_USE_XY,
    DOMAIN,
)
from homeassistant.const import ATTR_ENTITY_ID, CONF_ADDRESS, CONF_NAME
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError

from pytest_homeassistant_custom_component.common import MockConfigEntry

from tests_ha.conftest import ADDRESS, MESH_STATE

BLE_PATH = "custom_components.godox_mesh.bluetooth.async_ble_device_from_address"
#: MG4KR: tint, CIE xy, effects and gels.
MODEL = "00C2"
LIGHT = "light.light"


@pytest.fixture(name="sent")
def sent_fixture():
    frames: list[bytes] = []

    async def capture(_self, payload: bytes, *, dst: int | None = None) -> None:
        frames.append(payload)

    with patch.object(GodoxController, "send_payload", capture):
        yield frames


async def _setup(hass: HomeAssistant, **node) -> None:
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Light",
        unique_id=ADDRESS,
        data={CONF_ADDRESS: ADDRESS, CONF_MESH: dict(MESH_STATE)},
        options={
            CONF_NODES: [
                {CONF_NODE_ADDRESS: 2, CONF_NAME: "Light", CONF_RADIO_ID: MODEL, **node}
            ]
        },
    )
    entry.add_to_hass(hass)
    with patch(BLE_PATH, return_value=object()):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()


async def _call(hass: HomeAssistant, domain: str, service: str, data: dict) -> None:
    await hass.services.async_call(domain, service, data, blocking=True)
    await hass.async_block_till_done()


@pytest.mark.usefixtures("fake_ble")
async def test_a_failed_tint_send_fails_the_call(hass: HomeAssistant, sent) -> None:
    await _setup(hass)
    await _call(hass, "light", "turn_on", {ATTR_ENTITY_ID: LIGHT, "color_temp_kelvin": 4000})

    async def gone(_self, payload: bytes, *, dst: int | None = None) -> None:
        raise RuntimeError("radio gone")

    with patch.object(GodoxController, "send_payload", gone), pytest.raises(HomeAssistantError):
        await _call(
            hass, "number", "set_value",
            {ATTR_ENTITY_ID: "number.light_green_magenta", "value": 10},
        )


@pytest.mark.usefixtures("fake_ble")
async def test_an_xy_change_while_off_is_sent_at_the_next_turn_on(
    hass: HomeAssistant, sent
) -> None:
    """The slider's pair was once overwritten by the light's old one at turn-on."""
    await _setup(hass, **{CONF_USE_XY: True})
    await _call(
        hass, "light", "turn_on",
        {ATTR_ENTITY_ID: LIGHT, "xy_color": (0.4, 0.4), "brightness": 255},
    )
    await _call(hass, "light", "turn_off", {ATTR_ENTITY_ID: LIGHT})
    await _call(
        hass, "number", "set_value", {ATTR_ENTITY_ID: "number.light_colour_x", "value": 0.2}
    )
    sent.clear()

    await _call(hass, "light", "turn_on", {ATTR_ENTITY_ID: LIGHT})

    assert sent == [build_xy_command(100.0, 0.2, 0.4)]
    assert float(hass.states.get("number.light_colour_x").state) == 0.2


@pytest.mark.usefixtures("fake_ble")
async def test_a_light_saved_while_unavailable_keeps_its_brightness(
    hass: HomeAssistant,
) -> None:
    """An unavailable state carries no attributes; the brightness is saved apart."""
    from homeassistant.core import State
    from pytest_homeassistant_custom_component.common import (
        mock_restore_cache_with_extra_data,
    )

    mock_restore_cache_with_extra_data(
        hass, [(State(LIGHT, "unavailable"), {"off_by_power_command": False, "brightness": 77})]
    )
    await _setup(hass)

    entry = hass.config_entries.async_entries(DOMAIN)[0]
    assert entry.runtime_data.brightness_pct[2] == pytest.approx(77 / 255 * 100, abs=0.5)


@pytest.mark.usefixtures("fake_ble")
async def test_a_turn_on_whose_mode_frame_fails_after_power_on_shows_on(
    hass: HomeAssistant, sent
) -> None:
    """FE 00 went out, so the light is on, whatever happened to the next frame."""
    from custom_components.godox_mesh.const import CONF_POWER_COMMANDS

    await _setup(hass, **{CONF_POWER_COMMANDS: True})

    async def gone(_self, payload: bytes, *, dst: int | None = None) -> None:
        raise RuntimeError("radio gone")

    async def on(_self, *, dst=None):
        return None

    with (
        patch.object(GodoxController, "power_on", on),
        patch.object(GodoxController, "send_payload", gone),
        patch("custom_components.godox_mesh.light.POWER_ON_SETTLE_SECONDS", 0),
        pytest.raises(HomeAssistantError),
    ):
        await _call(hass, "light", "turn_on", {ATTR_ENTITY_ID: LIGHT})
    assert hass.states.get(LIGHT).state == "on"
