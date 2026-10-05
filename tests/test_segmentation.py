"""Access messages longer than one network PDU are sent segmented.

An unsegmented access PDU carries at most 11 bytes of access payload (opcode
and parameters): 15 bytes of upper transport PDU, 4 of them the TransMIC. A V2
frame (3 + 8) fits; most V3 frames and Config AppKey Add do not. The library
segments those as the Mesh Profile does (lower transport, SEG = 1, SZMIC = 0,
12 bytes per segment, one sequence number per segment), checked against the
specification's sample Message #6 (Mesh Profile 8.3.6), whose bytes are quoted
from BlueZ's ``unit/test-mesh-crypto.c``.
"""

from __future__ import annotations

from unittest.mock import AsyncMock

import pytest

from godox_mesh_bt.controller import GodoxController
from godox_mesh_bt.crypto import (
    MAX_UNSEGMENTED_ACCESS_PAYLOAD,
    build_vendor_access_payload,
    decrypt_proxy_network_pdu,
    pack_proxy_device_key_pdu,
    pack_proxy_device_key_pdus,
    pack_proxy_network_pdu,
    pack_proxy_network_pdus,
    proxy_network_pdu_origin,
    segment_upper_transport_pdu,
)
from godox_mesh_bt.state import MeshState

# Mesh Profile 8.3.6, Message #6: a segmented Config message, device key.
M6_NET_KEY = bytes.fromhex("7dd7364cd842ad18c17c2b820c84c3d6")
M6_DEV_KEY = bytes.fromhex("9d6dd0e96eb25dc19a40ed9914f8f03f")
M6_IV_INDEX = 0x12345678
M6_SEQ = 0x3129AB
M6_SRC = 0x0003
M6_DST = 0x1201
M6_TTL = 0x04
M6_ACCESS = bytes.fromhex("0056341263964771734fbd76e3b40519d1d94a48")
M6_LOWER = [
    bytes.fromhex("8026ac01ee9dddfd2169326d23f3afdf"),
    bytes.fromhex("8026ac21cfdc18c52fdef772e0e17308"),
]
M6_PACKETS = [
    bytes.fromhex("68cab5c5348a230afba8c63d4e686364979deaf4fd40961145939cda0e"),
    bytes.fromhex("681615b5dd4a846cae0c032bf0746f44f1b8cc8ce5edc57e55beed49c0"),
]

NET_KEY = bytes.fromhex("98b2e7ef8211c6deca2401adbe52e715")
APP_KEY = bytes.fromhex("fa0a2c615756eca3f896ce061ed4d890")


def test_the_upper_transport_pdu_is_cut_into_twelve_byte_segments() -> None:
    upper = bytes.fromhex("ee9dddfd2169326d23f3afdfcfdc18c52fdef772e0e17308")
    assert segment_upper_transport_pdu(0x00, upper, seq_zero=M6_SEQ & 0x1FFF) == M6_LOWER


def test_a_segmented_device_key_message_matches_sample_message_6() -> None:
    pdus = pack_proxy_device_key_pdus(
        M6_ACCESS, M6_NET_KEY, M6_DEV_KEY, M6_IV_INDEX, M6_SEQ, M6_SRC, M6_DST, M6_TTL
    )
    assert pdus == [b"\x00" + packet for packet in M6_PACKETS]


def test_each_segment_is_a_segment_of_the_sender() -> None:
    pdus = pack_proxy_device_key_pdus(
        M6_ACCESS, M6_NET_KEY, M6_DEV_KEY, M6_IV_INDEX, M6_SEQ, M6_SRC, M6_DST, M6_TTL
    )
    assert [proxy_network_pdu_origin(p, M6_NET_KEY, iv_index=M6_IV_INDEX) for p in pdus] == [
        (M6_SRC, True),
        (M6_SRC, True),
    ]


@pytest.mark.parametrize("length", [4, 11])
def test_a_message_that_fits_is_sent_unsegmented_and_unchanged(length: int) -> None:
    access = bytes(range(length))
    assert pack_proxy_network_pdus(access, NET_KEY, APP_KEY, 0, 7, 1, 2, 10) == [
        pack_proxy_network_pdu(access, NET_KEY, APP_KEY, 0, 7, 1, 2, 10)
    ]
    assert pack_proxy_device_key_pdus(access, NET_KEY, APP_KEY, 0, 7, 1, 2, 10) == [
        pack_proxy_device_key_pdu(access, NET_KEY, APP_KEY, 0, 7, 1, 2, 10)
    ]


def test_the_limit_is_eleven_bytes() -> None:
    assert MAX_UNSEGMENTED_ACCESS_PAYLOAD == 11
    assert len(pack_proxy_network_pdus(bytes(12), NET_KEY, APP_KEY, 0, 7, 1, 2, 10)) == 2


def test_an_application_key_message_is_segmented_with_akf_and_aid() -> None:
    # 24 bytes of access payload: 28 of upper transport PDU, three segments.
    access = bytes(range(24))
    pdus = pack_proxy_network_pdus(access, NET_KEY, APP_KEY, 0, 0x2001, 1, 2, 10)
    assert len(pdus) == 3
    origins = [proxy_network_pdu_origin(p, NET_KEY, iv_index=0) for p in pdus]
    assert origins == [(1, True)] * 3


def test_too_long_a_message_is_refused() -> None:
    # 32 segments of 12 bytes is the most SegN can number.
    with pytest.raises(ValueError, match="too long"):
        pack_proxy_network_pdus(bytes(32 * 12), NET_KEY, APP_KEY, 0, 7, 1, 2, 10)


def _controller(seq: int = 100) -> tuple[GodoxController, list[bytes], list[int]]:
    saved: list[int] = []
    state = MeshState(NET_KEY.hex(), APP_KEY.hex(), 1, 2, seq, 0)
    controller = GodoxController("AA:BB", state=state, state_writer=lambda s: saved.append(s.sequence_number))
    written: list[bytes] = []

    async def write(pdu: bytes) -> None:
        written.append(pdu)

    setattr(controller._client, "write_proxy", AsyncMock(side_effect=write))
    return controller, written, saved


async def test_a_long_frame_goes_out_in_segments_with_a_sequence_number_each() -> None:
    controller, written, saved = _controller(100)
    frame = bytes(13)  # 3 + 13 = 16 bytes: two segments
    await controller.send_payload(frame, dst=2)
    access = build_vendor_access_payload(0x0211F0, frame)
    assert written == pack_proxy_network_pdus(access, NET_KEY, APP_KEY, 0, 100, 1, 2, 10)
    assert len(written) == 2
    assert controller.state.sequence_number == 102
    assert saved == [101, 102]


async def test_the_sequence_number_is_saved_before_the_pdu_goes_out() -> None:
    """A crash between the write and the save must not reuse a sequence number."""
    controller, written, saved = _controller(100)
    seen_at_write: list[list[int]] = []

    async def write(pdu: bytes) -> None:
        seen_at_write.append(list(saved))
        written.append(pdu)

    setattr(controller._client, "write_proxy", AsyncMock(side_effect=write))
    await controller.send_payload(bytes(8), dst=2)
    assert seen_at_write == [[101]]


async def test_a_short_frame_is_sent_exactly_as_before() -> None:
    controller, written, _ = _controller(100)
    frame = bytes.fromhex("fe00ffffffffff7f")
    await controller.send_payload(frame, dst=2)
    access = build_vendor_access_payload(0x0211F0, frame)
    assert written == [pack_proxy_network_pdu(access, NET_KEY, APP_KEY, 0, 100, 1, 2, 10)]


def test_a_segment_acknowledgment_is_heard_and_not_taken_for_a_reply() -> None:
    """The light acknowledges segments with a control message (CTL = 1)."""
    from godox_mesh_bt.crypto import pack_proxy_control_pdu

    ack = pack_proxy_control_pdu(
        0x00, bytes.fromhex("0026ac00000003"), NET_KEY, iv_index=0, seq=5, src=2, dst=1, ttl=0
    )
    assert proxy_network_pdu_origin(ack, NET_KEY, iv_index=0) == (2, False)
    with pytest.raises(ValueError):
        decrypt_proxy_network_pdu(ack, NET_KEY, APP_KEY, iv_index=0)
