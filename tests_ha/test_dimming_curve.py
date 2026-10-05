"""The dimming-curve select, on the models whose app screen offers one.

``F0`` byte 4 is a dimming curve the light stores (ST-11): 0 linear, 1 S-curve,
2 exponential, 3 logarithmic, in the app's order. The app offers the choice
where the catalogue's ``dimmingCurveMode`` is 1, and so does this select.
Until a curve is chosen it is *unset*, and every ``F0`` carries ``FF``: most
families store the byte only when it is below 4, so the light keeps its own
curve (a TP or TPC light its exponential default). On SL RF lights ``FF``
resets the curve to linear; there is no value that preserves it.
"""

# derives-from: ST-11 @1486b88e70

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest
from custom_components.godox_mesh._lib.controller import GodoxController
from custom_components.godox_mesh.const import (
    CONF_MESH,
    CONF_NODE_ADDRESS,
    CONF_NODES,
    CONF_RADIO_ID,
    DOMAIN,
)
from homeassistant.components.light import ATTR_BRIGHTNESS, ATTR_EFFECT
from homeassistant.const import (
    ATTR_ENTITY_ID,
    CONF_ADDRESS,
    CONF_NAME,
    STATE_OFF,
    STATE_ON,
)
from homeassistant.core import HomeAssistant, State
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    mock_restore_cache,
)

from tests_ha.conftest import ADDRESS, MESH_STATE

BLE_PATH = "custom_components.godox_mesh.bluetooth.async_ble_device_from_address"
LIGHT = "light.light"
CURVE = "select.light_dimming_curve"

#: TP2R: dimmingCurveMode 1, effects, whole-percent brightness.
CURVE_MODEL = "002A"
#: SL200III Bi: dimmingCurveMode 0.
NO_CURVE_MODEL = "003F"


async def _setup(hass: HomeAssistant, radio_id: str, *, restore=()) -> None:
    mock_restore_cache(hass, list(restore))
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Light",
        unique_id=ADDRESS,
        data={CONF_ADDRESS: ADDRESS, CONF_MESH: dict(MESH_STATE)},
        options={
            CONF_NODES: [
                {CONF_NODE_ADDRESS: 2, CONF_NAME: "Light", CONF_RADIO_ID: radio_id}
            ]
        },
    )
    entry.add_to_hass(hass)
    with patch(BLE_PATH, return_value=object()):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()


@pytest.fixture(name="sent")
def sent_fixture():
    frames: list[bytes] = []

    async def capture(_self, payload: bytes, *, dst: int | None = None) -> None:
        frames.append(payload)

    with (
        patch.object(GodoxController, "send_payload", capture),
        patch.object(GodoxController, "power_on", AsyncMock()),
        patch.object(GodoxController, "power_off", AsyncMock()),
    ):
        yield frames


def _curves(frames: list[bytes]) -> list[int]:
    """Byte 4 of every ``F0`` sent."""
    return [f[4] for f in frames if f[0] == 0xF0]


async def _choose(hass: HomeAssistant, option: str) -> None:
    await hass.services.async_call(
        "select", "select_option", {ATTR_ENTITY_ID: CURVE, "option": option},
        blocking=True,
    )


async def _turn_on(hass: HomeAssistant, **data) -> None:
    await hass.services.async_call(
        "light", "turn_on", {ATTR_ENTITY_ID: LIGHT, **data}, blocking=True
    )


@pytest.mark.usefixtures("fake_ble")
async def test_offered_in_the_apps_order_with_an_unset_state(hass: HomeAssistant) -> None:
    await _setup(hass, CURVE_MODEL)
    state = hass.states.get(CURVE)
    assert state is not None
    assert state.attributes["options"] == [
        "unset", "linear", "s_curve", "exponential", "logarithmic",
    ]
    assert state.state == "unset"


@pytest.mark.usefixtures("fake_ble")
async def test_not_offered_where_the_app_offers_none(hass: HomeAssistant) -> None:
    await _setup(hass, NO_CURVE_MODEL)
    assert hass.states.get(CURVE) is None


@pytest.mark.usefixtures("fake_ble")
async def test_unset_sends_ff_so_the_light_keeps_its_own_curve(
    hass: HomeAssistant, sent
) -> None:
    await _setup(hass, CURVE_MODEL)
    await _turn_on(hass, **{ATTR_BRIGHTNESS: 128})
    await hass.services.async_call(
        "light", "turn_off", {ATTR_ENTITY_ID: LIGHT}, blocking=True
    )
    assert _curves(sent) == [0xFF, 0xFF]


@pytest.mark.usefixtures("fake_ble")
async def test_a_model_without_the_choice_sends_the_apps_linear(
    hass: HomeAssistant, sent
) -> None:
    await _setup(hass, NO_CURVE_MODEL)
    await _turn_on(hass)
    assert _curves(sent) == [0]


@pytest.mark.usefixtures("fake_ble")
async def test_choosing_a_curve_resends_colour_temperature_while_on(
    hass: HomeAssistant, sent
) -> None:
    await _setup(hass, CURVE_MODEL)
    await _turn_on(hass)
    sent.clear()
    await _choose(hass, "exponential")
    await hass.async_block_till_done()
    assert _curves(sent) == [2]
    assert hass.states.get(CURVE).state == "exponential"

    sent.clear()
    await _turn_on(hass, **{ATTR_BRIGHTNESS: 50})
    assert _curves(sent) == [2]


@pytest.mark.usefixtures("fake_ble")
async def test_choosing_a_curve_while_off_sends_nothing(
    hass: HomeAssistant, sent
) -> None:
    await _setup(hass, CURVE_MODEL)
    await _choose(hass, "s_curve")
    await hass.async_block_till_done()
    assert _curves(sent) == []
    assert hass.states.get(LIGHT).state == STATE_OFF
    await _turn_on(hass)
    assert _curves(sent) == [1]


@pytest.mark.usefixtures("fake_ble")
async def test_choosing_a_curve_during_an_effect_sends_nothing(
    hass: HomeAssistant, sent
) -> None:
    """An ``F0`` would end the effect (ST-04); the curve waits for the next one."""
    await _setup(hass, CURVE_MODEL)
    effect = hass.states.get(LIGHT).attributes["effect_list"][1]
    await _turn_on(hass, **{ATTR_EFFECT: effect})
    sent.clear()
    await _choose(hass, "logarithmic")
    await hass.async_block_till_done()
    assert [f for f in sent if f[0] != 0xFD] == []


@pytest.mark.usefixtures("fake_ble")
async def test_unset_again_stops_sending_a_curve(hass: HomeAssistant, sent) -> None:
    await _setup(hass, CURVE_MODEL)
    await _choose(hass, "linear")
    await _choose(hass, "unset")
    await _turn_on(hass)
    assert _curves(sent) == [0xFF]


@pytest.mark.usefixtures("fake_ble")
async def test_the_choice_is_restored_across_restarts(
    hass: HomeAssistant, sent
) -> None:
    await _setup(
        hass,
        CURVE_MODEL,
        restore=[
            State(CURVE, "logarithmic"),
            State(LIGHT, STATE_ON, {ATTR_BRIGHTNESS: 128}),
        ],
    )
    assert hass.states.get(CURVE).state == "logarithmic"
    await _turn_on(hass)
    assert _curves(sent) == [3]
