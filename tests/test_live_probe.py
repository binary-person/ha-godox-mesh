"""The live-probe harness's pure helpers.

The harness itself talks to a real light and is exercised by hand (see
docs/live/README.md); these are the parts that decide how a captured frame is
read, so a mistake here would silently mislabel evidence.
"""

from __future__ import annotations

import pytest

from godox_mesh_bt.research.live_probe import classify_status, split_opcode


@pytest.mark.parametrize(
    ("payload", "expected"),
    [
        # one-byte SIG opcode
        (bytes([0x04, 0xAA]), (0x04, b"\xaa")),
        # two-byte SIG opcode: Generic OnOff Status carrying 01
        (bytes([0x82, 0x04, 0x01]), (0x8204, b"\x01")),
        # three-byte vendor opcode, little-endian on the wire
        (bytes([0xF1, 0x11, 0x02, 0xA0, 0x28]), (0x0211F1, b"\xa0\x28")),
    ],
)
def test_split_opcode(payload: bytes, expected: tuple[int, bytes]) -> None:
    assert split_opcode(payload) == expected


@pytest.mark.parametrize(
    ("frame", "expected"),
    [
        # MCU report: bytes 4-5 ff ff, byte 6 not ff
        (bytes.fromhex("a0282d32ffff0160"), "report"),
        (bytes.fromhex("a3250800ffff0151"), "report"),
        # echo of an F0 command: its curve/tint/tenths tail
        (bytes.fromhex("a0282d3200000034"), "echo"),
        (bytes.fromhex("a0282832000009 7a".replace(" ", "")), "echo"),
        # echo of an F3 command: padded with ff through byte 6
        (bytes.fromhex("a3250200ffffff87"), "echo"),
    ],
)
def test_classify_status(frame: bytes, expected: str) -> None:
    assert classify_status(frame) == expected


def test_classify_status_rejects_non_status_frames() -> None:
    with pytest.raises(ValueError):
        classify_status(bytes.fromhex("af20000066ffff4c"))
