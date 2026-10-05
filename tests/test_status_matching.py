"""A status reply must answer the request it is returned for.

Every reply arrives on the same opcode, and the Bluetooth chip answers whatever
was asked last (RB-07), so a reply is only the answer to *this* request when it
comes from the node asked and carries the record asked for. Before these
checks, any status reply satisfied any pending request: a late reply from one
light, or to an earlier request for a different record, was returned as the
answer (RB-04 and RB-14 in docs/consolidated/protocol.md).
"""

# derives-from: RB-04 @bc82b7060c
# derives-from: RB-07 @b15d1f8eda
# derives-from: RB-14 @275a13c9ae

from __future__ import annotations

import asyncio

import pytest

from godox_mesh_bt.controller import StatusTimeout
from godox_mesh_bt.protocol import (
    RECORD_CURRENT,
    SUB_STATUS_CCT,
    SUB_STATUS_EFFECT,
    McuVersion,
    parse_mcu_version_response,
    parse_status_response,
)
import test_controller_status
from test_controller_status import connected, status_pdu

mesh_state = test_controller_status.mesh_state  # the same fixture

CCT_REPORT = bytes.fromhex("a0322832ffff017f")      # 50 %, 4000 K, SL60II Bi report
EFFECT_REPORT = bytes.fromhex("a32c0500ffff012b")   # effect 5 at 44 %, gear 0
CCT_ECHO = bytes.fromhex("a025293200000061")        # the MCU's copy of an F0 command


async def _answer(controller, state, frames, *, src=0x0002):
    await asyncio.sleep(0)
    for frame in frames:
        controller._handle_response(status_pdu(state, frame, src=src))


@pytest.mark.asyncio
async def test_current_mode_request_selects_record_03(mesh_state) -> None:
    controller, client = connected(mesh_state)
    task = asyncio.create_task(_answer(controller, mesh_state, [EFFECT_REPORT]))
    status = await controller.request_status(record=RECORD_CURRENT, timeout=1.0)
    await task
    assert status.sub_command == SUB_STATUS_EFFECT
    assert (status.brightness, status.effect, status.extra) == (44, 5, 0)


@pytest.mark.asyncio
async def test_a_reply_from_another_node_is_not_the_answer(mesh_state) -> None:
    controller, _ = connected(mesh_state)
    task = asyncio.create_task(_answer(controller, mesh_state, [CCT_REPORT], src=0x0003))
    with pytest.raises(StatusTimeout):
        await controller.request_status(dst=0x0002, timeout=0.1)
    await task


@pytest.mark.asyncio
async def test_a_reply_for_another_record_is_not_the_answer(mesh_state) -> None:
    """A late A3 reply must not be taken as the answer to an A0 request."""
    controller, _ = connected(mesh_state)
    task = asyncio.create_task(
        _answer(controller, mesh_state, [EFFECT_REPORT, CCT_REPORT])
    )
    status = await controller.request_status(record=SUB_STATUS_CCT, timeout=1.0)
    await task
    assert status.raw == CCT_REPORT


@pytest.mark.asyncio
async def test_current_mode_accepts_either_record(mesh_state) -> None:
    controller, _ = connected(mesh_state)
    task = asyncio.create_task(_answer(controller, mesh_state, [CCT_REPORT]))
    status = await controller.request_status(record=RECORD_CURRENT, timeout=1.0)
    await task
    assert status.sub_command == SUB_STATUS_CCT


# derives-from: RB-03 @2dfd4353aa
def test_report_and_echo_are_told_apart() -> None:
    """RB-03: bytes 4-5 ff ff and byte 6 not ff is a report; else an echo."""
    assert parse_status_response(CCT_REPORT).is_report
    assert parse_status_response(EFFECT_REPORT).is_report
    assert not parse_status_response(CCT_ECHO).is_report
    assert not parse_status_response(bytes.fromhex("a3250200ffffff87")).is_report


# derives-from: docs/apk/commands.md#af-30-product-and-mcu-version @fa0aacba45
def test_mcu_version_is_parsed_as_the_app_shows_it() -> None:
    """product version a + b/100 to two places, MCU version c."""
    assert parse_mcu_version_response(bytes.fromhex("af300105ffff00")) == McuVersion(
        product="1.05", mcu=0xFF, raw=bytes.fromhex("0105ff")
    )
    # b >= 100 carries into a, as the app's float arithmetic does.
    assert parse_mcu_version_response(bytes.fromhex("af30019603ffff")).product == "2.50"
    unset = parse_mcu_version_response(bytes.fromhex("af30ffffffffff93"))
    assert (unset.product, unset.mcu, unset.is_unset) == ("257.55", 255, True)
    assert not parse_mcu_version_response(bytes.fromhex("af300105ffff00")).is_unset


# derives-from: VR-02 @5250beb4f3
def test_an_sl_rf_echo_of_the_request_is_unset() -> None:
    """An SL RF MCU copies the chip's request bytes, so FD 03 reads 00 ff ff (VR-02).

    That is 2.55 whatever the firmware, not a version: shown as not reported.
    """
    echo = parse_mcu_version_response(bytes.fromhex("af3000ffffffff"))
    assert echo.is_unset
    assert str(echo) == "not reported (00 ff ff)"


# derives-from: RB-06 @36eb9aecaa
# derives-from: RB-15 @04e611381f
@pytest.mark.asyncio
async def test_current_mode_accepts_a_gel_echo(mesh_state) -> None:
    """RB-06, RB-15: after an F4 gel, record 03 holds its A4 echo, not a mode record.

    Rejecting it would time every current-mode poll out until the next colour
    or effect command.
    """
    gel_echo = bytes.fromhex("a428011414140063")
    controller, _ = connected(mesh_state)
    task = asyncio.create_task(_answer(controller, mesh_state, [gel_echo]))
    status = await controller.request_status(record=RECORD_CURRENT, timeout=1.0)
    await task
    assert status.sub_command == 0xA4
    assert (status.brightness, status.cct, status.effect) == (40, None, None)


# derives-from: RB-06 @36eb9aecaa
@pytest.mark.asyncio
async def test_current_mode_takes_any_record_the_mcu_wrote_last(mesh_state) -> None:
    """A battery MCU's A6 update lands in the last-frame buffer too (RB-06)."""
    battery = bytes.fromhex("a601000064ffff4e")
    controller, _ = connected(mesh_state)
    task = asyncio.create_task(_answer(controller, mesh_state, [battery]))
    status = await controller.request_status(record=RECORD_CURRENT, timeout=1.0)
    await task
    assert status.sub_command == 0xA6


def test_every_status_reply_reaches_the_listeners(mesh_state) -> None:
    """Polling is a lossy probe: replies go to listeners, whoever asked or not."""
    controller, _ = connected(mesh_state)
    seen: list[tuple[int, int]] = []
    remove = controller.add_status_listener(lambda src, s: seen.append((src, s.sub_command)))
    controller._handle_response(status_pdu(mesh_state, CCT_REPORT, src=0x0002))
    controller._handle_response(status_pdu(mesh_state, EFFECT_REPORT, src=0x0004))
    controller._handle_response(status_pdu(mesh_state, bytes.fromhex("a601000064ffff4e")))
    remove()
    controller._handle_response(status_pdu(mesh_state, CCT_REPORT))
    assert seen == [(0x0002, 0xA0), (0x0004, 0xA3), (0x0002, 0xA6)]


@pytest.mark.asyncio
async def test_a_probe_only_writes_the_request(mesh_state) -> None:
    controller, client = connected(mesh_state)
    await controller.send_status_probe(dst=0x0002, record=RECORD_CURRENT)
    assert client.write_gatt_char.await_count == 1


@pytest.mark.parametrize(
    ("request_name", "frame"),
    [
        ("request_battery", bytes.fromhex("a601000064ffff4e")),
        ("request_version", bytes.fromhex("af200000660000ff")),
        ("request_mcu_version", bytes.fromhex("af300102030000ff")),
    ],
)
@pytest.mark.asyncio
async def test_battery_and_version_replies_from_another_node_are_not_the_answer(
    mesh_state, request_name: str, frame: bytes
) -> None:
    """A battery or version reply answers only the node that was asked."""
    from godox_mesh_bt.protocol import build_v2_command

    frame = build_v2_command(frame[0], frame[6], frame[1:6])
    controller, _ = connected(mesh_state)
    task = asyncio.create_task(_answer(controller, mesh_state, [frame], src=0x0003))
    with pytest.raises(Exception, match="(?i)no|timeout|timed"):
        await getattr(controller, request_name)(dst=0x0002, timeout=0.1)
    await task
    # From the node asked, the same frame is the answer.
    task = asyncio.create_task(_answer(controller, mesh_state, [frame], src=0x0002))
    assert await getattr(controller, request_name)(dst=0x0002, timeout=1.0) is not None
    await task


def _segment_pdu(state, *, src: int) -> bytes:
    """A proxy PDU carrying one segment of a segmented access message (SEG=1)."""
    from godox_mesh_bt.crypto import encrypt_network_pdu, k2, obfuscate

    nid, enc_key, priv_key = k2(bytes.fromhex(state.network_key))
    lower_transport = bytes([0x80 | 0x40]) + bytes(3) + bytes(12)  # SEG, AKF; SZMIC/SeqZero/SegO/SegN; segment
    body = encrypt_network_pdu(state.provisioner_address, lower_transport, enc_key,
                               state.iv_index, 700, src, 10)
    network = bytes([((state.iv_index & 1) << 7) | nid]) + body
    return bytes([0x00]) + obfuscate(network, priv_key, state.iv_index)


def test_a_segment_of_a_long_reply_still_counts_as_the_light_answering(mesh_state) -> None:
    """RB-08: records A7-AA arrive segmented and are not reassembled, but the
    light did answer -- availability must not treat it as silent."""
    controller, _ = connected(mesh_state)
    heard: list[int] = []
    controller.add_heard_listener(heard.append)
    controller._handle_response(_segment_pdu(mesh_state, src=0x0004))
    controller._handle_response(status_pdu(mesh_state, CCT_REPORT, src=0x0002))
    assert heard == [0x0004, 0x0002]
