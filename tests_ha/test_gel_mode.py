"""Gel mode is part of the light entity's state, as an effect is.

A gel frame carries a brightness, and a light keeps one brightness for every
mode (ST-01): the vendor app re-sends the mode it shows, with the shared
brightness, on every brightness change and power-on (docs/apk/state.md). So
once a gel is picked, the light entity re-sends the gel -- not a colour frame,
which would take the light out of gel mode (ST-04) -- on a brightness change,
a turn-on and a 0 % turn-off (PW-07). Choosing a colour, a colour temperature
or an effect leaves gel mode, and the gel select then shows that no gel is
active (its ``none`` option, which can also be picked: like the effect list's
"Off", it sends the light's colour). The gel number is the catalogue's
``sortNum`` (GL-02).

The MG4KR has a gel (catalogue version 2, so ``F8``), tint, CIE xy and a
dimming curve; its family is C1.
"""

# derives-from: ST-01 @3b35c3299b
# derives-from: ST-04 @c486a9f28f
# derives-from: PW-07 @285f8b8b60
# derives-from: GL-02 @385af753a1
# derives-from: docs/apk/state.md#what-each-action-writes-and-sends @d8bdb9cc67

from __future__ import annotations

from unittest.mock import patch

import pytest
from custom_components.godox_mesh._lib.controller import GodoxController
from custom_components.godox_mesh._lib.protocol import build_color_chip_command
from custom_components.godox_mesh.capabilities import capabilities_for_radio_id
from custom_components.godox_mesh.const import (
    CONF_MESH,
    CONF_NODE_ADDRESS,
    CONF_NODES,
    CONF_POWER_COMMANDS,
    CONF_RADIO_ID,
    CONF_USE_XY,
    DOMAIN,
    GEL_NONE,
)
from homeassistant.components.light import (
    ATTR_BRIGHTNESS,
    ATTR_COLOR_TEMP_KELVIN,
    ATTR_EFFECT,
    ATTR_HS_COLOR,
)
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
GEL = "select.light_gel"
TINT = "number.light_green_magenta"
CURVE = "select.light_dimming_curve"
COLOUR_X = "number.light_colour_x"
MODEL = "00C2"  # MG4KR
CHIP = capabilities_for_radio_id(MODEL).color_chips[3]


def _gel(pct: float) -> bytes:
    return build_color_chip_command(
        pct, brand=CHIP.brand, number=CHIP.number, sub_brand=CHIP.sub_brand, version=2
    )


async def _setup(
    hass: HomeAssistant,
    *,
    restore: list[State] | None = None,
    power_commands: bool = False,
    use_xy: bool = False,
) -> None:
    if restore is not None:
        mock_restore_cache(hass, restore)
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Light",
        unique_id=ADDRESS,
        data={CONF_ADDRESS: ADDRESS, CONF_MESH: dict(MESH_STATE)},
        options={
            CONF_NODES: [
                {
                    CONF_NODE_ADDRESS: 2,
                    CONF_NAME: "Light",
                    CONF_RADIO_ID: MODEL,
                    CONF_POWER_COMMANDS: power_commands,
                    CONF_USE_XY: use_xy,
                }
            ]
        },
    )
    entry.add_to_hass(hass)
    with patch(BLE_PATH, return_value=object()):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()


@pytest.fixture(name="sent")
def sent_fixture():
    """Every frame put on the wire, with FE power commands as ``"on"``/``"off"``."""
    frames: list[bytes | str] = []

    async def capture(_self, payload: bytes, *, dst: int | None = None) -> None:
        frames.append(payload)

    async def on(_self, *, dst=None):
        frames.append("on")

    async def off(_self, *, dst=None):
        frames.append("off")

    with (
        patch.object(GodoxController, "send_payload", capture),
        patch.object(GodoxController, "power_on", on),
        patch.object(GodoxController, "power_off", off),
        patch("custom_components.godox_mesh.light.POWER_ON_SETTLE_SECONDS", 0),
    ):
        yield frames


async def _light(hass: HomeAssistant, service: str, **data) -> None:
    await hass.services.async_call(
        "light", service, {ATTR_ENTITY_ID: LIGHT, **data}, blocking=True
    )
    await hass.async_block_till_done()


async def _select(hass: HomeAssistant, entity: str, option: str) -> None:
    await hass.services.async_call(
        "select", "select_option", {ATTR_ENTITY_ID: entity, "option": option}, blocking=True
    )
    await hass.async_block_till_done()


async def _on_in_gel_mode(hass: HomeAssistant, sent: list) -> None:
    """The light on at 50 % (128 of 255 is 50.2 % in tenths), with a gel picked."""
    await _light(hass, "turn_on", **{ATTR_BRIGHTNESS: 128})
    await _select(hass, GEL, CHIP.label)
    assert sent[-1] == _gel(50.2)
    sent.clear()


# -- staying in gel mode ---------------------------------------------------------------


@pytest.mark.usefixtures("fake_ble")
async def test_a_brightness_change_in_gel_mode_re_sends_the_gel(
    hass: HomeAssistant, sent
) -> None:
    await _setup(hass)
    await _on_in_gel_mode(hass, sent)
    await _light(hass, "turn_on", **{ATTR_BRIGHTNESS: 255})
    assert sent == [_gel(100.0)]
    assert hass.states.get(GEL).state == CHIP.label


@pytest.mark.usefixtures("fake_ble")
async def test_off_at_zero_percent_sends_the_gel_at_zero_and_on_restores_it(
    hass: HomeAssistant, sent
) -> None:
    """Off is the current mode at 0 %, and the gel is the current mode (PW-07)."""
    await _setup(hass)
    await _on_in_gel_mode(hass, sent)
    await _light(hass, "turn_off")
    assert sent == [_gel(0)]
    assert hass.states.get(LIGHT).state == STATE_OFF
    sent.clear()
    await _light(hass, "turn_on")
    assert sent == [_gel(50.2)]
    assert hass.states.get(GEL).state == CHIP.label


@pytest.mark.usefixtures("fake_ble")
async def test_with_the_power_command_a_turn_on_sends_the_gel_after_it(
    hass: HomeAssistant, sent
) -> None:
    await _setup(hass, power_commands=True)
    await _light(hass, "turn_on", **{ATTR_BRIGHTNESS: 128})
    await _select(hass, GEL, CHIP.label)
    sent.clear()
    await _light(hass, "turn_off")
    assert sent == ["off"]
    sent.clear()
    await _light(hass, "turn_on")
    assert sent == ["on", _gel(50.2)]


@pytest.mark.usefixtures("fake_ble")
async def test_picking_a_gel_ends_a_running_effect(hass: HomeAssistant, sent) -> None:
    await _setup(hass)
    await _light(hass, "turn_on", **{ATTR_EFFECT: "Candle"})
    assert hass.states.get(LIGHT).attributes[ATTR_EFFECT] == "Candle"
    await _select(hass, GEL, CHIP.label)
    assert hass.states.get(LIGHT).attributes[ATTR_EFFECT] is None
    sent.clear()
    await _light(hass, "turn_on", **{ATTR_BRIGHTNESS: 255})
    assert sent == [_gel(100.0)]


@pytest.mark.usefixtures("fake_ble")
async def test_tint_and_dimming_curve_do_not_leave_gel_mode(
    hass: HomeAssistant, sent
) -> None:
    """Both ride F0, which would switch the light to colour temperature (ST-04):
    in gel mode they are kept for the next colour-temperature frame."""
    await _setup(hass)
    await _on_in_gel_mode(hass, sent)
    await hass.services.async_call(
        "number", "set_value", {ATTR_ENTITY_ID: TINT, "value": 20}, blocking=True
    )
    await _select(hass, CURVE, "linear")
    assert sent == []
    assert hass.states.get(GEL).state == CHIP.label


# -- leaving gel mode -----------------------------------------------------------------


@pytest.mark.usefixtures("fake_ble")
@pytest.mark.parametrize(
    ("change", "first_byte"),
    [
        ({ATTR_COLOR_TEMP_KELVIN: 4000}, 0xF0),
        ({ATTR_HS_COLOR: (120, 50)}, 0xF1),
        ({ATTR_EFFECT: "Candle"}, 0xF7),
        # The effect list's "Off" sends the colour, as the gel select's none does.
        ({ATTR_EFFECT: "Off"}, 0xF0),
    ],
)
async def test_a_colour_or_effect_leaves_gel_mode_and_the_select_says_so(
    hass: HomeAssistant, sent, change, first_byte
) -> None:
    await _setup(hass)
    await _on_in_gel_mode(hass, sent)
    await _light(hass, "turn_on", **change)
    assert len(sent) == 1 and sent[0][0] == first_byte
    assert hass.states.get(GEL).state == GEL_NONE
    sent.clear()
    await _light(hass, "turn_on", **{ATTR_BRIGHTNESS: 255})
    assert len(sent) == 1 and sent[0][0] == first_byte, "no gel after leaving gel mode"


@pytest.mark.usefixtures("fake_ble")
async def test_a_colour_coordinate_leaves_gel_mode(hass: HomeAssistant, sent) -> None:
    await _setup(hass, use_xy=True)
    await _on_in_gel_mode(hass, sent)
    await hass.services.async_call(
        "number", "set_value", {ATTR_ENTITY_ID: COLOUR_X, "value": 0.4}, blocking=True
    )
    await hass.async_block_till_done()
    assert len(sent) == 1 and sent[0][0] == 0xFA
    assert hass.states.get(GEL).state == GEL_NONE


@pytest.mark.usefixtures("fake_ble")
async def test_choosing_no_gel_while_on_sends_the_lights_colour(
    hass: HomeAssistant, sent
) -> None:
    await _setup(hass)
    await _on_in_gel_mode(hass, sent)
    await _select(hass, GEL, GEL_NONE)
    assert len(sent) == 1 and sent[0][0] == 0xF0
    assert hass.states.get(GEL).state == GEL_NONE


@pytest.mark.usefixtures("fake_ble")
async def test_choosing_no_gel_while_off_waits_for_the_next_turn_on(
    hass: HomeAssistant, sent
) -> None:
    await _setup(hass)
    await _on_in_gel_mode(hass, sent)
    await _light(hass, "turn_off")
    sent.clear()
    await _select(hass, GEL, GEL_NONE)
    assert sent == []
    assert hass.states.get(LIGHT).state == STATE_OFF
    await _light(hass, "turn_on")
    assert len(sent) == 1 and sent[0][0] == 0xF0


@pytest.mark.usefixtures("fake_ble")
async def test_the_select_starts_with_no_gel(hass: HomeAssistant, sent) -> None:
    await _setup(hass)
    assert hass.states.get(GEL).state == GEL_NONE
    assert GEL_NONE in hass.states.get(GEL).attributes["options"]
    await _light(hass, "turn_on")
    assert len(sent) == 1 and sent[0][0] == 0xF0


# -- across a restart -----------------------------------------------------------------


@pytest.mark.usefixtures("fake_ble")
async def test_gel_mode_survives_a_restart(hass: HomeAssistant, sent) -> None:
    await _setup(
        hass,
        restore=[
            State(LIGHT, STATE_ON, {ATTR_BRIGHTNESS: 128}),
            State(GEL, CHIP.label),
        ],
    )
    assert hass.states.get(GEL).state == CHIP.label
    await _light(hass, "turn_on", **{ATTR_BRIGHTNESS: 255})
    assert sent == [_gel(100.0)]


@pytest.mark.usefixtures("fake_ble")
async def test_no_gel_survives_a_restart(hass: HomeAssistant, sent) -> None:
    await _setup(
        hass,
        restore=[State(LIGHT, STATE_ON, {ATTR_BRIGHTNESS: 128}), State(GEL, GEL_NONE)],
    )
    assert hass.states.get(GEL).state == GEL_NONE
    await _light(hass, "turn_on", **{ATTR_BRIGHTNESS: 255})
    assert len(sent) == 1 and sent[0][0] == 0xF0
