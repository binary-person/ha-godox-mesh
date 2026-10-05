"""What a control does when Home Assistant believes the light is off.

The gel select and the register controls (control mode, smoothness, accessory
recognition) can be used while the light entity shows off. What the light then
does depends on how it was switched off and, after the power command, on its
MCU family (PW-05):

- **0 % brightness** (the default) leaves the light on at 0 %. A gel frame must
  carry a brightness, and any non-zero brightness lights it (PW-07), whatever
  the family, so the gel goes out at the brightness a turn-on would restore and
  the light entity shows on. A register write carries no brightness and leaves
  it dark, so it is sent and the entity stays off.
- **Power command** (``FE 01``): where the family is known, Home Assistant
  follows the light -- it sends, and shows the light on where the family turns
  on at that frame (C1, C4, C8 for ``F0``/``F7``), off where it stores it (C2,
  C5, and every frame a family does not act on). Where the family is unknown,
  it does what the vendor app does while it believes a light is off: a gel is
  stored and sent at the next turn-on, and a register write is sent at once,
  since the app sends device settings whatever it believes (ST-10). Holding a
  gel is just gel mode while off: the light entity's next turn-on sends the gel
  it is in (tests_ha/test_gel_mode.py), and gel mode is restored across a
  restart.

Each family's behaviour is taken from the generated capability table (a model
of that family), applied to the MG4KR, which has a gel and both register
selects, so every family is exercised through the same controls.
"""

# derives-from: PW-05 @83da0ab41e
# derives-from: PW-06 @4d2bf55cdd
# derives-from: PW-07 @285f8b8b60

from __future__ import annotations

import dataclasses
from unittest.mock import patch

import pytest
from custom_components.godox_mesh._lib.controller import GodoxController
from custom_components.godox_mesh._lib.protocol import (
    build_color_chip_command,
    build_smoothness_command,
)
from custom_components.godox_mesh.capabilities import (
    GodoxWhileOff,
    capabilities_for_radio_id,
)
from custom_components.godox_mesh.const import (
    CONF_MESH,
    CONF_NODE_ADDRESS,
    CONF_NODES,
    CONF_POWER_COMMANDS,
    CONF_RADIO_ID,
    DOMAIN,
)
from custom_components.godox_mesh.models import (
    HOLD,
    SEND_KEEP_OFF,
    SEND_SHOW_ON,
    GodoxNode,
    while_off_action,
)
from homeassistant.components.light import ATTR_BRIGHTNESS, ATTR_COLOR_TEMP_KELVIN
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
SMOOTHNESS = "select.light_dimming_smoothness"

#: MG4KR: a gel (catalogue version 2, so F8) and every register select.
MODEL = "00C2"
#: A model of each family, whose generated ``while_off`` is applied to MODEL.
FAMILY_MODEL = {
    "C1": "002A",  # TP2R
    "C2": "007D",  # LP400R
    "C3": "001D",  # UL150Bi II
    "C4": "00B6",  # SL200 RF
    "C5": "00BD",  # OP200R
    "C8": "00A8",  # LP800Bi
    "unknown": "003F",  # SL200III Bi, SH79F6442P: firmware not published
}
#: 128 of 255 as the MG4KR sends it: tenths of a percent.
RESTORED_PCT = 50.2


def _caps_with(family: str):
    """MODEL's capabilities with the while-off behaviour of *family*."""
    while_off = capabilities_for_radio_id(FAMILY_MODEL[family]).while_off
    return dataclasses.replace(capabilities_for_radio_id(MODEL), while_off=while_off)


async def _setup(hass: HomeAssistant, family: str, *, power_commands: bool) -> None:
    """One MG4KR, restored off at brightness 128, with *family*'s behaviour."""
    mock_restore_cache(hass, [State(LIGHT, STATE_OFF, {ATTR_BRIGHTNESS: 128})])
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
                }
            ]
        },
    )
    entry.add_to_hass(hass)
    with patch(BLE_PATH, return_value=object()):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()


@pytest.fixture(name="family")
def family_fixture(request):
    """Patch MODEL's capabilities to a family's while-off behaviour."""
    family = request.param
    caps = _caps_with(family)
    with patch.object(GodoxNode, "capabilities", property(lambda _node: caps)):
        yield family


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


def _gel_frame(pct: float) -> bytes:
    chip = capabilities_for_radio_id(MODEL).color_chips[0]
    return build_color_chip_command(
        pct, brand=chip.brand, number=chip.number, sub_brand=chip.sub_brand, version=2
    )


async def _pick_gel(hass: HomeAssistant) -> str:
    # The first option is "none"; the first gel follows it.
    option = hass.states.get(GEL).attributes["options"][1]
    await hass.services.async_call(
        "select", "select_option", {ATTR_ENTITY_ID: GEL, "option": option}, blocking=True
    )
    return option


async def _pick_smoothness(hass: HomeAssistant) -> None:
    await hass.services.async_call(
        "select",
        "select_option",
        {ATTR_ENTITY_ID: SMOOTHNESS, "option": "OFF"},
        blocking=True,
    )


#: "OFF" is code 2 on the MG4KR.
SMOOTHNESS_OFF = build_smoothness_command(2)


# -- the decision itself ------------------------------------------------------------


@pytest.mark.parametrize(
    ("while_off", "frame", "power_commands", "action"),
    [
        # 0 % off: the light is on at 0 %, so the family does not matter.
        (None, "F8", False, SEND_SHOW_ON),
        (None, "FC", False, SEND_KEEP_OFF),
        (GodoxWhileOff(), "F8", False, SEND_SHOW_ON),
        # Power command: the family decides.
        (GodoxWhileOff(turns_on=frozenset({"F8"})), "F8", True, SEND_SHOW_ON),
        (GodoxWhileOff(turns_on=frozenset({"F8"})), "FC", True, SEND_KEEP_OFF),
        (GodoxWhileOff(), "F8", True, SEND_KEEP_OFF),
        # C3: lit, but still off inside (PW-06) -- neither on nor off is true.
        (GodoxWhileOff(lit_stays_off=frozenset({"F0"})), "F0", True, HOLD),
        # Unknown family: do what the vendor app does.
        (None, "F8", True, HOLD),
        # ...which sends device settings whatever it believes (ST-10).
        (None, "FC", True, SEND_KEEP_OFF),
    ],
)
def test_the_action_for_a_command_while_off(
    while_off, frame, power_commands, action
) -> None:
    caps = dataclasses.replace(capabilities_for_radio_id(MODEL), while_off=while_off)
    node = GodoxNode(address=2, name="Light", power_commands=power_commands)
    with patch.object(GodoxNode, "capabilities", property(lambda _node: caps)):
        assert while_off_action(node, frame) == action


# -- power command, by family -------------------------------------------------------


@pytest.mark.usefixtures("fake_ble")
@pytest.mark.parametrize("family", ["C1", "C4"], indirect=True)
async def test_a_gel_while_off_lights_c1_and_c4_and_the_light_follows(
    hass: HomeAssistant, family, sent
) -> None:
    await _setup(hass, family, power_commands=True)
    await _pick_gel(hass)
    assert sent == [_gel_frame(RESTORED_PCT)]
    state = hass.states.get(LIGHT)
    assert state.state == STATE_ON
    assert state.attributes[ATTR_BRIGHTNESS] == 128


@pytest.mark.usefixtures("fake_ble")
@pytest.mark.parametrize("family", ["C2", "C3", "C5", "C8"], indirect=True)
async def test_a_gel_while_off_is_stored_by_the_other_families(
    hass: HomeAssistant, family, sent
) -> None:
    """C2 and C5 store it; C3 and C8 do not act on a gel frame at all."""
    await _setup(hass, family, power_commands=True)
    option = await _pick_gel(hass)
    assert sent == [_gel_frame(RESTORED_PCT)]
    assert hass.states.get(LIGHT).state == STATE_OFF
    assert hass.states.get(GEL).state == option


@pytest.mark.usefixtures("fake_ble")
@pytest.mark.parametrize("family", ["C4"], indirect=True)
async def test_a_register_write_while_off_lights_c4_and_the_light_follows(
    hass: HomeAssistant, family, sent
) -> None:
    await _setup(hass, family, power_commands=True)
    await _pick_smoothness(hass)
    assert sent == [SMOOTHNESS_OFF]
    state = hass.states.get(LIGHT)
    assert state.state == STATE_ON
    assert state.attributes[ATTR_BRIGHTNESS] == 128


@pytest.mark.usefixtures("fake_ble")
@pytest.mark.parametrize("family", ["C1", "C2", "C3", "C5", "C8"], indirect=True)
async def test_a_register_write_while_off_leaves_the_other_families_off(
    hass: HomeAssistant, family, sent
) -> None:
    await _setup(hass, family, power_commands=True)
    await _pick_smoothness(hass)
    assert sent == [SMOOTHNESS_OFF]
    assert hass.states.get(LIGHT).state == STATE_OFF
    assert hass.states.get(SMOOTHNESS).state == "OFF"


@pytest.mark.usefixtures("fake_ble")
@pytest.mark.parametrize("family", ["unknown"], indirect=True)
async def test_an_unknown_family_holds_a_gel_until_the_next_turn_on(
    hass: HomeAssistant, family, sent
) -> None:
    """As the vendor app: stored while off, sent by the next power-on."""
    await _setup(hass, family, power_commands=True)
    option = await _pick_gel(hass)
    assert sent == []
    assert hass.states.get(GEL).state == option
    assert hass.states.get(LIGHT).state == STATE_OFF

    await hass.services.async_call(
        "light", "turn_on", {ATTR_ENTITY_ID: LIGHT}, blocking=True
    )
    # The held gel replaces the colour frame a turn-on would otherwise send.
    assert sent == ["on", _gel_frame(RESTORED_PCT)]
    assert hass.states.get(LIGHT).state == STATE_ON

    sent.clear()
    await hass.services.async_call(
        "light", "turn_off", {ATTR_ENTITY_ID: LIGHT}, blocking=True
    )
    await hass.services.async_call(
        "light", "turn_on", {ATTR_ENTITY_ID: LIGHT}, blocking=True
    )
    # Still in gel mode: every turn-on sends the gel, as the app re-sends the
    # mode it shows.
    assert sent == ["off", "on", _gel_frame(RESTORED_PCT)]


@pytest.mark.usefixtures("fake_ble")
@pytest.mark.parametrize("family", ["unknown"], indirect=True)
async def test_a_colour_asked_for_at_turn_on_replaces_a_held_gel(
    hass: HomeAssistant, family, sent
) -> None:
    await _setup(hass, family, power_commands=True)
    await _pick_gel(hass)
    await hass.services.async_call(
        "light",
        "turn_on",
        {ATTR_ENTITY_ID: LIGHT, ATTR_COLOR_TEMP_KELVIN: 4000},
        blocking=True,
    )
    assert sent[0] == "on"
    assert len(sent) == 2 and sent[1][0] == 0xF0


@pytest.mark.usefixtures("fake_ble")
@pytest.mark.parametrize("family", ["unknown"], indirect=True)
async def test_an_unknown_family_is_sent_a_register_write_at_once_as_the_app_does(
    hass: HomeAssistant, family, sent
) -> None:
    """The app sends device settings whatever it believes the power state is (ST-10)."""
    await _setup(hass, family, power_commands=True)
    await _pick_smoothness(hass)
    assert sent == [SMOOTHNESS_OFF]
    assert hass.states.get(LIGHT).state == STATE_OFF


@pytest.mark.usefixtures("fake_ble")
@pytest.mark.parametrize("family", ["unknown"], indirect=True)
async def test_a_held_gel_survives_a_restart(hass: HomeAssistant, family, sent) -> None:
    """The gel select's restored state is gel mode: the next turn-on sends it."""
    option = capabilities_for_radio_id(MODEL).color_chips[0].label
    mock_restore_cache(
        hass, [State(LIGHT, STATE_OFF, {ATTR_BRIGHTNESS: 128}), State(GEL, option)]
    )
    entry = MockConfigEntry(
        domain=DOMAIN, title="Light", unique_id=ADDRESS,
        data={CONF_ADDRESS: ADDRESS, CONF_MESH: dict(MESH_STATE)},
        options={CONF_NODES: [{CONF_NODE_ADDRESS: 2, CONF_NAME: "Light",
                               CONF_RADIO_ID: MODEL, CONF_POWER_COMMANDS: True}]},
    )
    entry.add_to_hass(hass)
    with patch(BLE_PATH, return_value=object()):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    assert sent == []
    await hass.services.async_call(
        "light", "turn_on", {ATTR_ENTITY_ID: LIGHT}, blocking=True
    )
    assert sent == ["on", _gel_frame(RESTORED_PCT)]


# -- 0 % brightness off --------------------------------------------------------------


@pytest.mark.usefixtures("fake_ble")
@pytest.mark.parametrize("family", ["unknown", "C2", "C4"], indirect=True)
async def test_with_zero_percent_off_a_gel_lights_any_light_and_it_shows_on(
    hass: HomeAssistant, family, sent
) -> None:
    """Off at 0 % leaves the light on, so a gel at a real brightness lights it."""
    await _setup(hass, family, power_commands=False)
    await _pick_gel(hass)
    assert sent == [_gel_frame(RESTORED_PCT)]
    state = hass.states.get(LIGHT)
    assert state.state == STATE_ON
    assert state.attributes[ATTR_BRIGHTNESS] == 128


@pytest.mark.usefixtures("fake_ble")
@pytest.mark.parametrize("family", ["unknown", "C4"], indirect=True)
async def test_with_zero_percent_off_a_register_write_leaves_it_dark(
    hass: HomeAssistant, family, sent
) -> None:
    await _setup(hass, family, power_commands=False)
    await _pick_smoothness(hass)
    assert sent == [SMOOTHNESS_OFF]
    assert hass.states.get(LIGHT).state == STATE_OFF


# -- while on ------------------------------------------------------------------------


@pytest.mark.usefixtures("fake_ble")
@pytest.mark.parametrize("family", ["unknown"], indirect=True)
async def test_while_on_everything_is_sent_at_once(
    hass: HomeAssistant, family, sent
) -> None:
    await _setup(hass, family, power_commands=True)
    await hass.services.async_call(
        "light", "turn_on", {ATTR_ENTITY_ID: LIGHT}, blocking=True
    )
    sent.clear()
    await _pick_gel(hass)
    await _pick_smoothness(hass)
    assert sent == [_gel_frame(RESTORED_PCT), SMOOTHNESS_OFF]
    assert hass.states.get(LIGHT).state == STATE_ON
