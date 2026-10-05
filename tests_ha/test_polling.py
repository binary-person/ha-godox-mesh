"""Polling live state, which works on stock firmware for brightness."""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest
from custom_components.godox_mesh._lib.protocol import parse_status_response
from custom_components.godox_mesh.const import (
    CONF_MESH,
    CONF_NODE_ADDRESS,
    CONF_NODES,
    CONF_RADIO_ID,
    CONF_READBACK,
    DOMAIN,
)
from homeassistant.components.light import ATTR_BRIGHTNESS, ATTR_COLOR_TEMP_KELVIN
from homeassistant.const import (
    ATTR_ASSUMED_STATE,
    CONF_ADDRESS,
    CONF_NAME,
    STATE_ON,
)
from homeassistant.core import HomeAssistant, State

from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    mock_restore_cache,
)

from tests_ha.conftest import ADDRESS, MESH_STATE, ProbeAnswers, answer_probes

BLE_PATH = "custom_components.godox_mesh.bluetooth.async_ble_device_from_address"
ENTITY = "light.key"

# Captured from an SL200III Bi.
COMMAND_ECHO = "a06441320000000c"  # 100% / 6500K, written by a command
PANEL_WRITE = "a04d3800ffff01f0"  # 77%, written by the light's own knob


async def _setup(hass: HomeAssistant, *, readback: bool) -> MockConfigEntry:
    # On/off is command-driven -- the light does not report power state -- so a
    # polled light shows its brightness and colour only while it is on. Restore
    # it on so the poll's values are visible, the way a running light would be.
    mock_restore_cache(hass, [State(ENTITY, STATE_ON)])
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Key",
        unique_id=ADDRESS,
        data={CONF_ADDRESS: ADDRESS, CONF_MESH: dict(MESH_STATE)},
        options={
            CONF_NODES: [
                {CONF_NODE_ADDRESS: 2, CONF_NAME: "Key", CONF_RADIO_ID: "003F"}
            ],
            CONF_READBACK: readback,
        },
    )
    entry.add_to_hass(hass)
    with patch(BLE_PATH, return_value=object()):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    return entry


@pytest.mark.usefixtures("fake_ble")
async def test_polling_off_keeps_the_state_assumed(hass: HomeAssistant) -> None:
    """Without polling the entity is optimistic, as before."""
    await _setup(hass, readback=False)
    assert hass.states.get(ENTITY).attributes[ATTR_ASSUMED_STATE] is True


@pytest.mark.usefixtures("fake_ble")
async def test_polling_reports_live_brightness(hass: HomeAssistant) -> None:
    """A polled light shows the brightness the hardware reports."""
    status = parse_status_response(bytes.fromhex(PANEL_WRITE))
    with answer_probes(status):
        await _setup(hass, readback=True)
        state = hass.states.get(ENTITY)
        # 77% of the 1-100 scale, converted to Home Assistant's 0-255.
        assert state.attributes[ATTR_BRIGHTNESS] == pytest.approx(196, abs=2)
        # Brightness is real, so the state is no longer assumed.
        assert state.attributes.get(ATTR_ASSUMED_STATE) is not True


# derives-from: RB-03 @2dfd4353aa
@pytest.mark.usefixtures("fake_ble")
async def test_polling_accepts_cct_from_a_command_echo(hass: HomeAssistant) -> None:
    """A command's echo carries the commanded colour temperature, and is shown.

    An echo matches the command by construction (RB-03), so this checks only
    that the value is applied, not that the light is reporting truthfully."""
    status = parse_status_response(bytes.fromhex(COMMAND_ECHO))
    with answer_probes(status):
        await _setup(hass, readback=True)
        assert hass.states.get(ENTITY).attributes[ATTR_COLOR_TEMP_KELVIN] == 6500


@pytest.mark.usefixtures("fake_ble")
async def test_polling_uses_the_reported_cct(hass: HomeAssistant) -> None:
    """The colour temperature a light reports is shown, not second-guessed.

    An earlier version discarded it whenever the reply carried the 0xFF markers,
    believing those meant "panel-written, so stale". Hardware disproved that: an
    SL60II Bi sends those markers on replies whose colour temperature is live and
    exact, so the rule threw away good data.
    """
    status = parse_status_response(bytes.fromhex(PANEL_WRITE))
    with answer_probes(status):
        await _setup(hass, readback=True)
        assert hass.states.get(ENTITY).attributes[ATTR_COLOR_TEMP_KELVIN] == status.cct


@pytest.mark.usefixtures("fake_ble")
async def test_a_model_that_reports_live_cct_has_it_used(hass: HomeAssistant) -> None:
    """Whatever the light reports is what is shown, for every model.

    Two attempts to infer from the wire format which colour temperatures were
    trustworthy were both wrong, so the heuristic was deleted. A reported value
    is used as received, whichever model sends it; a user whose light reports a
    wrong one turns colour-temperature polling off instead.
    """
    live = parse_status_response(bytes.fromhex("a03c283200000061"))  # 60% / 4000K
    with answer_probes(live):
        await _setup(hass, readback=True)
        assert hass.states.get(ENTITY).attributes[ATTR_COLOR_TEMP_KELVIN] == 4000


@pytest.mark.usefixtures("fake_ble")
async def test_a_light_that_does_not_answer_stays_usable(hass: HomeAssistant) -> None:
    """A failed poll must not break the entity."""

    with answer_probes(None):
        await _setup(hass, readback=True)
        assert hass.states.get(ENTITY) is not None


@pytest.mark.usefixtures("fake_ble")
async def test_a_node_that_does_not_answer_keeps_the_connection(
    hass: HomeAssistant,
) -> None:
    """Polling a node that cannot be reached must not tear down the connection.

    The request fails at the mesh level -- the node did not reply -- while the
    proxy connection is still up. Dropping it would make every poll of an
    unreachable light re-open the connection.
    """
    from custom_components.godox_mesh._lib import GodoxController

    # Fail the probe's write itself, so it flows through the link's own error
    # handling rather than being short-circuited at the link method.
    with patch.object(
        GodoxController,
        "send_status_probe",
        AsyncMock(side_effect=TimeoutError("write failed")),
    ):
        entry = await _setup(hass, readback=True)

    # The immediate poll failed, but the proxy connection is still held.
    assert entry.runtime_data.link._controller.is_connected


@pytest.mark.usefixtures("fake_ble")
async def test_colour_temperature_polling_can_be_turned_off(
    hass: HomeAssistant,
) -> None:
    """A user whose light reports a wrong colour temperature can opt out.

    Brightness keeps updating; only the colour temperature is left alone. This
    is the escape hatch for a light that reports a colour temperature which is
    not its real setting -- the SL200III Bi does, after its own dial is used.
    """
    from custom_components.godox_mesh.const import CONF_POLL_CCT
    from homeassistant.components.light import ATTR_BRIGHTNESS

    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Key",
        unique_id=ADDRESS,
        data={CONF_ADDRESS: ADDRESS, CONF_MESH: dict(MESH_STATE)},
        options={
            CONF_NODES: [
                {CONF_NODE_ADDRESS: 2, CONF_NAME: "Key", CONF_RADIO_ID: "003F"}
            ],
            CONF_READBACK: True,
            CONF_POLL_CCT: False,
        },
    )
    mock_restore_cache(hass, [State(ENTITY, STATE_ON)])
    entry.add_to_hass(hass)
    # a command echo, whose colour temperature would normally be used
    status = parse_status_response(bytes.fromhex(COMMAND_ECHO))
    assert status.cct == 6500
    with (
        patch(BLE_PATH, return_value=object()),
        answer_probes(status),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    state = hass.states.get(ENTITY)
    # brightness still tracks the light ...
    assert state.attributes[ATTR_BRIGHTNESS] is not None
    # ... but the reported colour temperature was not applied
    assert state.attributes[ATTR_COLOR_TEMP_KELVIN] != 6500


@pytest.mark.usefixtures("fake_ble")
async def test_brightness_polling_can_be_turned_off(hass: HomeAssistant) -> None:
    """A user whose light reports a wrong brightness can opt out of trusting it.

    Colour temperature keeps updating; only the brightness level is left at what
    was last commanded. This is the escape hatch for a light that reports a
    brightness which is not its real setting.
    """
    from custom_components.godox_mesh.const import CONF_POLL_BRIGHTNESS

    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Key",
        unique_id=ADDRESS,
        data={CONF_ADDRESS: ADDRESS, CONF_MESH: dict(MESH_STATE)},
        options={
            CONF_NODES: [
                {CONF_NODE_ADDRESS: 2, CONF_NAME: "Key", CONF_RADIO_ID: "003F"}
            ],
            CONF_READBACK: True,
            CONF_POLL_BRIGHTNESS: False,
        },
    )
    mock_restore_cache(hass, [State(ENTITY, STATE_ON)])
    entry.add_to_hass(hass)
    status = parse_status_response(bytes.fromhex(PANEL_WRITE))  # reports 77%
    assert status.brightness == 77
    with (
        patch(BLE_PATH, return_value=object()),
        answer_probes(status),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    state = hass.states.get(ENTITY)
    # The reported 77% (~196 on the 0-255 scale) was not applied: the level
    # stays at what was last commanded (the entity's default of full).
    assert state.attributes[ATTR_BRIGHTNESS] == 255


# derives-from: RB-10 @f671c98ed2
@pytest.mark.usefixtures("fake_ble")
async def test_a_poll_does_not_turn_an_off_light_on(hass: HomeAssistant) -> None:
    """With power commands, a poll must not resurrect a light that is off.

    Powering off with FE 01 leaves the brightness setting intact, so the status
    record still reports a non-zero brightness (RB-10). The poll must not read
    that as "on" -- the bug this guards against flipped a just-turned-off light
    straight back on on the next readback.
    """
    from custom_components.godox_mesh.const import CONF_POWER_COMMANDS

    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Key",
        unique_id=ADDRESS,
        data={CONF_ADDRESS: ADDRESS, CONF_MESH: dict(MESH_STATE)},
        options={
            CONF_NODES: [
                {CONF_NODE_ADDRESS: 2, CONF_NAME: "Key", CONF_RADIO_ID: "003F",
                 CONF_POWER_COMMANDS: True}
            ],
            CONF_READBACK: True,
        },
    )
    entry.add_to_hass(hass)  # no restored state: the light starts off
    status = parse_status_response(bytes.fromhex(PANEL_WRITE))  # reports 77%
    assert status.brightness == 77
    with (
        patch(BLE_PATH, return_value=object()),
        answer_probes(status),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    # The poll saw 77 %, but the light was never turned on, so it stays off.
    assert hass.states.get(ENTITY).state == "off"


async def _setup_nodes(hass: HomeAssistant, nodes: list[dict], **entry_opts):
    """Set up an entry with explicit node dicts and optional entry-wide options."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Key",
        unique_id=ADDRESS,
        data={CONF_ADDRESS: ADDRESS, CONF_MESH: dict(MESH_STATE)},
        options={CONF_NODES: nodes, **entry_opts},
    )
    mock_restore_cache(
        hass, [State(f"light.{node[CONF_NAME].lower()}", STATE_ON) for node in nodes]
    )
    entry.add_to_hass(hass)
    with patch(BLE_PATH, return_value=object()):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    return entry


@pytest.mark.usefixtures("fake_ble")
async def test_a_node_setting_overrides_the_entry_wide_fallback(
    hass: HomeAssistant,
) -> None:
    """An explicit per-node readback:false beats a legacy entry-wide readback:true."""
    from custom_components.godox_mesh.const import CONF_POLL_INTERVAL  # noqa: F401

    status = parse_status_response(bytes.fromhex(PANEL_WRITE))
    with answer_probes(status):
        await _setup_nodes(
            hass,
            [
                {
                    CONF_NODE_ADDRESS: 2,
                    CONF_NAME: "Key",
                    CONF_RADIO_ID: "003F",
                    CONF_READBACK: False,
                }
            ],
            **{CONF_READBACK: True},
        )
    assert hass.states.get(ENTITY).attributes[ATTR_ASSUMED_STATE] is True


@pytest.mark.usefixtures("fake_ble")
async def test_readback_is_per_node(hass: HomeAssistant) -> None:
    """One node can poll while a sibling on the same mesh does not."""
    status = parse_status_response(bytes.fromhex(PANEL_WRITE))
    with answer_probes(status):
        await _setup_nodes(
            hass,
            [
                {
                    CONF_NODE_ADDRESS: 2,
                    CONF_NAME: "Key",
                    CONF_RADIO_ID: "003F",
                    CONF_READBACK: True,
                },
                {
                    CONF_NODE_ADDRESS: 4,
                    CONF_NAME: "Fill",
                    CONF_RADIO_ID: "003F",
                    CONF_READBACK: False,
                },
            ],
        )
    assert hass.states.get("light.key").attributes.get(ATTR_ASSUMED_STATE) is not True
    assert hass.states.get("light.fill").attributes[ATTR_ASSUMED_STATE] is True


@pytest.mark.usefixtures("fake_ble")
async def test_a_light_goes_unavailable_after_repeated_failed_polls(
    hass: HomeAssistant,
) -> None:
    """A polled light that stops answering is shown unavailable after a few tries."""
    from datetime import timedelta

    from homeassistant.const import STATE_UNAVAILABLE
    from homeassistant.util import dt as dt_util
    from pytest_homeassistant_custom_component.common import async_fire_time_changed

    from custom_components.godox_mesh.const import (
        CONF_POLL_INTERVAL,
        FAILED_POLLS_BEFORE_UNAVAILABLE,
    )

    with answer_probes(None):
        await _setup_nodes(
            hass,
            [
                {
                    CONF_NODE_ADDRESS: 2,
                    CONF_NAME: "Key",
                    CONF_RADIO_ID: "003F",
                    CONF_READBACK: True,
                    CONF_POLL_INTERVAL: 10,
                }
            ],
        )
        # The immediate poll on add failed once, but one strike is not enough.
        assert hass.states.get(ENTITY).state != STATE_UNAVAILABLE

        for i in range(1, FAILED_POLLS_BEFORE_UNAVAILABLE + 1):
            async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=11 * i))
            await hass.async_block_till_done()

        assert hass.states.get(ENTITY).state == STATE_UNAVAILABLE


@pytest.mark.usefixtures("fake_ble")
async def test_a_light_recovers_when_it_answers_again(hass: HomeAssistant) -> None:
    """Availability comes back on the first successful poll."""
    from datetime import timedelta

    from homeassistant.const import STATE_UNAVAILABLE
    from homeassistant.util import dt as dt_util
    from pytest_homeassistant_custom_component.common import async_fire_time_changed

    from custom_components.godox_mesh.const import CONF_POLL_INTERVAL

    status = parse_status_response(bytes.fromhex(PANEL_WRITE))
    light = ProbeAnswers(None)
    with light.patch():
        await _setup_nodes(
            hass,
            [
                {
                    CONF_NODE_ADDRESS: 2,
                    CONF_NAME: "Key",
                    CONF_RADIO_ID: "003F",
                    CONF_READBACK: True,
                    CONF_POLL_INTERVAL: 10,
                }
            ],
        )
        for i in range(1, 4):
            async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=11 * i))
            await hass.async_block_till_done()
        assert hass.states.get(ENTITY).state == STATE_UNAVAILABLE

        # The light answers again.
        light.reply = status
        async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=200))
        await hass.async_block_till_done()

        assert hass.states.get(ENTITY).state != STATE_UNAVAILABLE


@pytest.mark.usefixtures("fake_ble")
async def test_an_unpolled_light_never_goes_unavailable(hass: HomeAssistant) -> None:
    """A light without readback has no poll, so no availability signal -- it stays."""
    from homeassistant.const import STATE_UNAVAILABLE

    await _setup(hass, readback=False)
    assert hass.states.get(ENTITY).state != STATE_UNAVAILABLE


@pytest.mark.usefixtures("fake_ble")
async def test_a_reply_ignored_for_a_command_still_counts_as_heard(
    hass: HomeAssistant,
) -> None:
    """Availability is "was the light heard", not "was a reply used".

    A reply dropped because a command overlaps its probe still proves the light
    is reachable. Otherwise a light being adjusted continuously would drift to
    unavailable while answering every probe.
    """
    from datetime import timedelta

    from homeassistant.const import STATE_UNAVAILABLE
    from homeassistant.util import dt as dt_util
    from pytest_homeassistant_custom_component.common import async_fire_time_changed

    from custom_components.godox_mesh.const import (
        CONF_POLL_INTERVAL,
        FAILED_POLLS_BEFORE_UNAVAILABLE,
    )

    status = parse_status_response(bytes.fromhex(PANEL_WRITE))

    def reply(_record):
        # a command to the light just before every probe
        for entry in hass.config_entries.async_entries(DOMAIN):
            entry.runtime_data.link.note_command(2)
        return status

    with ProbeAnswers(reply).patch():
        await _setup_nodes(
            hass,
            [{CONF_NODE_ADDRESS: 2, CONF_NAME: "Key", CONF_RADIO_ID: "003F",
              CONF_READBACK: True, CONF_POLL_INTERVAL: 10}],
        )
        for i in range(1, FAILED_POLLS_BEFORE_UNAVAILABLE + 2):
            async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=11 * i))
            await hass.async_block_till_done()
    assert hass.states.get(ENTITY).state != STATE_UNAVAILABLE


@pytest.mark.usefixtures("fake_ble")
async def test_the_poll_interval_triggers_a_repeat_poll(hass: HomeAssistant) -> None:
    """The per-light timer polls again after its interval elapses."""
    from datetime import timedelta

    from homeassistant.util import dt as dt_util
    from pytest_homeassistant_custom_component.common import async_fire_time_changed
    from custom_components.godox_mesh.const import CONF_POLL_INTERVAL

    status = parse_status_response(bytes.fromhex(PANEL_WRITE))
    light = ProbeAnswers(status)
    with light.patch():
        await _setup_nodes(
            hass,
            [
                {
                    CONF_NODE_ADDRESS: 2,
                    CONF_NAME: "Key",
                    CONF_RADIO_ID: "003F",
                    CONF_READBACK: True,
                    CONF_POLL_INTERVAL: 10,
                }
            ],
        )
        after_setup = len(light.records)  # the immediate probe on add
        async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=11))
        await hass.async_block_till_done()
        assert len(light.records) > after_setup


@pytest.mark.usefixtures("fake_ble")
async def test_a_segment_of_a_long_reply_counts_as_the_light_answering(hass: HomeAssistant) -> None:
    """RB-08: a light in a mode whose record is 9-13 bytes answers in segments the
    library does not reassemble; availability must still count it as heard."""
    entry = await _setup(hass, readback=True)
    link = entry.runtime_data.link
    before = link.last_heard_at(2)
    for listener in link._controller._heard_listeners:
        listener(2)
    heard = link.last_heard_at(2)
    assert heard is not None and (before is None or heard >= before)
