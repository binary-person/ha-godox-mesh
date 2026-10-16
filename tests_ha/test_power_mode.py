"""How a light is switched off, and what a poll may conclude from that.

Power state is in no status record (RB-10), so a light switched off with the
power command (``FE 01``) cannot be seen to be off by polling, and one switched
off at its own panel cannot be seen at all. Brightness *is* reported, for
commands and panel changes alike (RB-11), so by default "off" is brightness 0:
turning off sends the current mode at 0 %, turning on sends the last brightness
again, and a poll reads on/off from the reported brightness. The power command
remains available per light.

Brightness 0 as off was checked on an SL60II Bi: a colour-temperature or effect
command at 0 % reports brightness 0 in record 03, and the next non-zero command
restores it (PW-07).
"""

# derives-from: PW-07 @285f8b8b60
# derives-from: RB-10 @f671c98ed2
# derives-from: RB-11 @f2ffe05ab7

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, patch

import pytest
from custom_components.godox_mesh._lib.protocol import parse_status_response
from custom_components.godox_mesh.const import (
    CONF_MESH,
    CONF_NODE_ADDRESS,
    CONF_NODES,
    CONF_POWER_COMMANDS,
    CONF_POWER_ON_FIRST,
    CONF_RADIO_ID,
    CONF_READBACK,
    DOMAIN,
    POWER_ON_SETTLE_SECONDS,
)
from custom_components.godox_mesh.mesh import GodoxMeshLink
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

from tests_ha.conftest import ADDRESS, MESH_STATE, ProbeAnswers

BLE_PATH = "custom_components.godox_mesh.bluetooth.async_ble_device_from_address"
ENTITY = "light.key"

CCT_50 = parse_status_response(bytes.fromhex("a0322832ffff017f"))   # 50 %, 4000 K
CCT_OFF = parse_status_response(bytes.fromhex("a0002832ffff01fc"))  # 0 %, 4000 K
EFFECT_OFF = parse_status_response(bytes.fromhex("a3000600ffff01ae"))  # Candle at 0 %
EFFECT_ON = parse_status_response(bytes.fromhex("a3280600ffff01b9"))   # Candle at 40 %


async def _setup(hass, *, power_commands=None, power_on_first=None, readback=False,
                 on=True, status=None):
    if on:
        mock_restore_cache(hass, [State(ENTITY, STATE_ON, {ATTR_BRIGHTNESS: 128})])
    node = {CONF_NODE_ADDRESS: 2, CONF_NAME: "Key", CONF_RADIO_ID: "003F",
            CONF_READBACK: readback}
    if power_commands is not None:
        node[CONF_POWER_COMMANDS] = power_commands
    if power_on_first is not None:
        node[CONF_POWER_ON_FIRST] = power_on_first
    entry = MockConfigEntry(
        domain=DOMAIN, title="Key", unique_id=ADDRESS,
        data={CONF_ADDRESS: ADDRESS, CONF_MESH: dict(MESH_STATE)},
        options={CONF_NODES: [node]},
    )
    entry.add_to_hass(hass)
    poll = ProbeAnswers(status if status is not None else CCT_50)
    with patch(BLE_PATH, return_value=object()), poll.patch():
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    return entry, poll


async def _call(hass, service, **data):
    await hass.services.async_call(
        "light", service, {ATTR_ENTITY_ID: ENTITY, **data}, blocking=True
    )


@pytest.mark.usefixtures("fake_ble")
async def test_off_is_brightness_zero_by_default(hass: HomeAssistant) -> None:
    await _setup(hass)
    with patch.object(GodoxMeshLink, "async_set_light", AsyncMock()) as light, \
         patch.object(GodoxMeshLink, "async_turn_off", AsyncMock()) as power_off:
        await _call(hass, "turn_off")
    power_off.assert_not_awaited()
    assert light.await_args.kwargs["brightness_pct"] == 0
    assert hass.states.get(ENTITY).state == STATE_OFF


@pytest.mark.usefixtures("fake_ble")
async def test_on_restores_the_last_brightness(hass: HomeAssistant) -> None:
    await _setup(hass)
    with patch.object(GodoxMeshLink, "async_set_light", AsyncMock()) as light, \
         patch.object(GodoxMeshLink, "async_turn_on", AsyncMock()) as power_on:
        await _call(hass, "turn_off")
        await _call(hass, "turn_on")
    power_on.assert_not_awaited()  # brightness alone, unless chosen
    assert light.await_args.kwargs["brightness_pct"] == pytest.approx(50, abs=1)
    state = hass.states.get(ENTITY)
    assert state.state == STATE_ON
    assert state.attributes[ATTR_BRIGHTNESS] == 128


@pytest.mark.usefixtures("fake_ble")
async def test_off_during_an_effect_keeps_the_effect(hass: HomeAssistant) -> None:
    await _setup(hass)
    with patch.object(GodoxMeshLink, "async_set_effect", AsyncMock()) as effect:
        await _call(hass, "turn_on", **{ATTR_EFFECT: "Candle"})
        await _call(hass, "turn_off")
    assert effect.await_args.kwargs["brightness_pct"] == 0
    assert effect.await_args.kwargs["effect"] == 6


@pytest.mark.usefixtures("fake_ble")
async def test_power_commands_when_chosen(hass: HomeAssistant) -> None:
    await _setup(hass, power_commands=True)
    with patch.object(GodoxMeshLink, "async_set_light", AsyncMock()), \
         patch.object(GodoxMeshLink, "async_turn_off", AsyncMock()) as power_off:
        await _call(hass, "turn_off")
    power_off.assert_awaited_once()


@pytest.mark.usefixtures("fake_ble")
async def test_power_on_waits_before_the_colour_command(hass: HomeAssistant) -> None:
    """After FE 00 the next command waits, so the light has finished switching on."""
    await _setup(hass, power_commands=True, on=False)
    order: list[str] = []
    real_sleep = asyncio.sleep

    async def sleep(delay, *args, **kwargs):
        order.append(f"sleep {delay}")
        await real_sleep(0)

    with patch.object(GodoxMeshLink, "async_turn_on",
                      AsyncMock(side_effect=lambda *a, **k: order.append("FE 00"))), \
         patch.object(GodoxMeshLink, "async_set_light",
                      AsyncMock(side_effect=lambda *a, **k: order.append("F0"))), \
         patch("custom_components.godox_mesh.light.asyncio.sleep", sleep):
        await _call(hass, "turn_on")
    assert order == ["FE 00", f"sleep {POWER_ON_SETTLE_SECONDS}", "F0"]


@pytest.mark.usefixtures("fake_ble")
async def test_a_poll_reads_off_from_brightness_zero(hass: HomeAssistant) -> None:
    """Default mode: the panel turned to 0 shows the light off; the level is kept."""
    await _setup(hass, readback=True, status=CCT_OFF)
    state = hass.states.get(ENTITY)
    assert state.state == STATE_OFF
    # The last non-zero level is kept, so turning on returns to it.
    assert state.attributes.get(ATTR_BRIGHTNESS) is None  # HA hides it while off


@pytest.mark.usefixtures("fake_ble")
async def test_a_poll_reads_on_from_a_nonzero_brightness(hass: HomeAssistant) -> None:
    await _setup(hass, readback=True, on=False, status=CCT_50)
    state = hass.states.get(ENTITY)
    assert state.state == STATE_ON
    assert state.attributes[ATTR_BRIGHTNESS] == pytest.approx(128, abs=2)


@pytest.mark.usefixtures("fake_ble")
async def test_a_poll_of_an_effect_at_zero_is_off(hass: HomeAssistant) -> None:
    await _setup(hass, readback=True, status=EFFECT_OFF)
    assert hass.states.get(ENTITY).state == STATE_OFF


# derives-from: FX-05 @9cdb501975
@pytest.mark.usefixtures("fake_ble")
async def test_a_poll_shows_the_running_effect(hass: HomeAssistant) -> None:
    """FX-05: record 03 carrying an A3 frame names the effect (F3 models, SH79F6442P)."""
    await _setup(hass, readback=True, status=EFFECT_ON)
    state = hass.states.get(ENTITY)
    assert state.state == STATE_ON
    assert state.attributes[ATTR_EFFECT].startswith("Candle")


# derives-from: RB-10 @f671c98ed2
@pytest.mark.usefixtures("fake_ble")
async def test_power_command_mode_never_reads_power_from_a_poll(
    hass: HomeAssistant,
) -> None:
    """With FE power commands, a poll cannot tell on from off (RB-10)."""
    await _setup(hass, power_commands=True, readback=True, on=False, status=CCT_50)
    assert hass.states.get(ENTITY).state == STATE_OFF


# derives-from: RB-04 @bc82b7060c
@pytest.mark.usefixtures("fake_ble")
async def test_a_poll_that_raced_a_command_is_discarded(hass: HomeAssistant) -> None:
    """RB-04: a reply to a probe sent before the user acted is the light as it was.

    The probe goes out, the user sets full brightness, and only then does the
    reply -- 50 %, from before -- arrive. It must not overwrite the new value.
    """
    from datetime import timedelta

    from homeassistant.util import dt as dt_util
    from pytest_homeassistant_custom_component.common import async_fire_time_changed

    entry, _ = await _setup(hass, readback=True, status=CCT_50)
    link = entry.runtime_data.link
    with ProbeAnswers(None).patch(), \
         patch.object(GodoxMeshLink, "async_set_light", AsyncMock()):
        async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=31))
        await hass.async_block_till_done()          # probe sent, no reply yet
        await _call(hass, "turn_on", **{ATTR_BRIGHTNESS: 255})
        link._on_status(2, CCT_50)                   # the late reply
        await hass.async_block_till_done()
    assert hass.states.get(ENTITY).attributes[ATTR_BRIGHTNESS] == 255


def test_a_reply_with_no_recent_probe_is_ignored() -> None:
    """A reply more than PROBE_ANSWER_WINDOW_SECONDS after its probe answers nothing."""
    import time
    from unittest.mock import MagicMock

    from custom_components.godox_mesh.const import PROBE_ANSWER_WINDOW_SECONDS

    link = GodoxMeshLink.__new__(GodoxMeshLink)
    link._heard, link._last_command, link._status_handlers = {}, {}, {}
    handler = MagicMock()
    link._status_handlers[2] = handler
    link._probed = {2: time.monotonic() - PROBE_ANSWER_WINDOW_SECONDS - 1}
    link._on_status(2, CCT_50)
    handler.assert_not_called()
    assert link._heard[2]  # but it was heard from
    link._probed = {2: time.monotonic()}
    link._on_status(2, CCT_50)
    handler.assert_called_once_with(CCT_50)


# derives-from: RB-06 @36eb9aecaa
@pytest.mark.usefixtures("fake_ble")
async def test_a_battery_frame_in_record_03_falls_back_to_the_mode_record(
    hass: HomeAssistant,
) -> None:
    """RB-06: 03 can hold a non-mode record; the light then probes A0 instead."""
    battery = parse_status_response(bytes.fromhex("a601000064ffff4e"))
    light = ProbeAnswers(lambda record: battery if record == 0x03 else CCT_OFF)
    mock_restore_cache(hass, [State(ENTITY, STATE_ON, {ATTR_BRIGHTNESS: 128})])
    entry = MockConfigEntry(
        domain=DOMAIN, title="Key", unique_id=ADDRESS,
        data={CONF_ADDRESS: ADDRESS, CONF_MESH: dict(MESH_STATE)},
        options={CONF_NODES: [{CONF_NODE_ADDRESS: 2, CONF_NAME: "Key",
                               CONF_RADIO_ID: "003F", CONF_READBACK: True}]},
    )
    entry.add_to_hass(hass)
    with patch(BLE_PATH, return_value=object()), light.patch():
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    assert light.records[:2] == [0x03, 0xA0]
    assert hass.states.get(ENTITY).state == STATE_OFF  # from the A0 probe's 0 %


@pytest.mark.usefixtures("fake_ble")
async def test_power_on_first_when_chosen(hass: HomeAssistant) -> None:
    """Brings back a light switched off by the power command elsewhere."""
    await _setup(hass, power_on_first=True)
    with patch.object(GodoxMeshLink, "async_set_light", AsyncMock()), \
         patch.object(GodoxMeshLink, "async_turn_on", AsyncMock()) as power_on:
        await _call(hass, "turn_off")
        await _call(hass, "turn_on")
        power_on.assert_awaited_once()
        await _call(hass, "turn_on", **{ATTR_BRIGHTNESS: 200})
    power_on.assert_awaited_once()  # only from off


async def test_the_settings_form_is_in_sections(hass: HomeAssistant) -> None:
    """The per-light settings are grouped, and the off method is a choice."""
    from custom_components.godox_mesh.capabilities import capabilities_for_radio_id
    from custom_components.godox_mesh.config_flow import (
        _light_settings_fields,
        _light_settings_from_input,
    )

    fields = _light_settings_fields(
        capabilities_for_radio_id("003F"), readback=True, poll_cct=False,
        poll_brightness=True, poll_interval=10,
    )
    assert [getattr(k, "schema", k) for k in fields] == ["switching", "reading"]
    assert _light_settings_from_input(
        fields,
        {"switching": {CONF_POWER_COMMANDS: "power", CONF_POWER_ON_FIRST: False},
         "reading": {CONF_READBACK: True, "poll_interval": 20}}
    ) == {CONF_POWER_COMMANDS: True, CONF_POWER_ON_FIRST: False, CONF_READBACK: True,
          "poll_interval": 20}


# derives-from: ST-08 @985732b5ab
@pytest.mark.parametrize(
    ("radio_id", "attributes", "current"),
    [
        # A full-colour light in HSI mode: record 03 is its A1 record, and A0
        # holds the last colour-temperature state, not the current one.
        ("002A", {"color_mode": "hs", "hs_color": (30.0, 50.0)}, "a1500a0132ff0049"),
        # A newer-effect-frame light in an effect: its effect record is A7, and
        # A3, which it never writes, holds the Bluetooth chip's boot value.
        ("00AD", {"effect": "Lightning"}, "a70a32000102ff0c"),
    ],
)
@pytest.mark.usefixtures("fake_ble")
async def test_no_fallback_to_a_record_that_does_not_hold_the_current_mode(
    hass: HomeAssistant, radio_id: str, attributes: dict, current: str
) -> None:
    """ST-08: falling back to A0 or A3 would apply a stale record."""
    reply = parse_status_response(bytes.fromhex(current))
    light = ProbeAnswers(lambda record: reply if record == 0x03 else CCT_OFF)
    mock_restore_cache(
        hass, [State(ENTITY, STATE_ON, {ATTR_BRIGHTNESS: 128, **attributes})]
    )
    entry = MockConfigEntry(
        domain=DOMAIN, title="Key", unique_id=ADDRESS,
        data={CONF_ADDRESS: ADDRESS, CONF_MESH: dict(MESH_STATE)},
        options={CONF_NODES: [{CONF_NODE_ADDRESS: 2, CONF_NAME: "Key",
                               CONF_RADIO_ID: radio_id, CONF_READBACK: True}]},
    )
    entry.add_to_hass(hass)
    with patch(BLE_PATH, return_value=object()), light.patch():
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    assert light.records == [0x03]
    state = hass.states.get(ENTITY)
    assert state.state == STATE_ON
    assert state.attributes[ATTR_BRIGHTNESS] == 128
