"""Tests for the Godox V2 status request/response and the wider command set.

Mapped from a UL150Bi II firmware image and confirmed against an SL200III Bi;
see docs/consolidated/protocol.md.
"""

from __future__ import annotations

import pytest

from godox_mesh_bt.protocol import (
    SUB_EFFECT,
    SUB_FAN,
    SUB_POWER,
    SUB_SET_CCT,
    SUB_STATUS_REQUEST,
    SUB_STATUS_CCT,
    SUB_STATUS_EFFECT,
    StatusResponse,
    build_effect_command,
    build_fan_command,
    build_status_request,
    build_v2_command,
    parse_status_response,
)


def test_sub_command_constants_match_the_firmware_dispatch() -> None:
    """The values the light's receive dispatch actually tests for."""
    assert (SUB_POWER, SUB_SET_CCT, SUB_EFFECT, SUB_FAN, SUB_STATUS_REQUEST) == (
        0xFE,
        0xF0,
        0xF3,
        0xF5,
        0xFD,
    )


# derives-from: RB-05 @e43ecad1bf
# derives-from: RB-07 @b15d1f8eda
def test_status_request_is_a_well_formed_v2_frame() -> None:
    frame = build_status_request()

    assert len(frame) == 8
    assert frame[0] == SUB_STATUS_REQUEST
    # Byte 1 selects the request; 1 is a status record.
    assert frame[1] == 0x01
    # The end byte selects the record (RB-05). Padding it with 0xFF would
    # return the previous reply again rather than a record (RB-07).
    assert frame == build_v2_command(SUB_STATUS_REQUEST, 0xA0, bytes([0x01]))


def test_parses_a_real_cct_status_reply() -> None:
    """Captured from an SL200III Bi answering a 0xFD request."""
    reply = parse_status_response(bytes.fromhex("a00a1b32ffff01f9"))

    assert reply.sub_command == SUB_STATUS_CCT
    assert reply.brightness == 10
    assert reply.cct == 2700
    assert reply.effect is None
    assert reply.raw.hex() == "a00a1b32ffff01f9"


# derives-from: RB-05 @e43ecad1bf
def test_parses_an_effect_status_reply() -> None:
    """An 0xA3 record carries the effect: brightness, symbol, gear (RB-05)."""
    frame = build_v2_command(SUB_STATUS_EFFECT, 0x01, bytes([50, 4, 7, 0xFF]))
    reply = parse_status_response(frame)

    assert reply.sub_command == SUB_STATUS_EFFECT
    assert reply.brightness == 50
    assert reply.effect == 4
    assert reply.cct is None


def test_status_response_rejects_a_bad_checksum() -> None:
    bad = bytearray(bytes.fromhex("a00a1b32ffff01f9"))
    bad[-1] ^= 0xFF
    with pytest.raises(ValueError, match="checksum"):
        parse_status_response(bytes(bad))


def test_status_response_rejects_an_unknown_sub_command() -> None:
    frame = build_v2_command(0x12, 0x00, bytes([1, 2, 3]))
    with pytest.raises(ValueError, match="not a status record"):
        parse_status_response(frame)


@pytest.mark.parametrize("effect", [1, 3, 4, 5, 6, 7, 8])
def test_effect_command_accepts_the_ids_the_firmware_dispatches(effect: int) -> None:
    frame = build_effect_command(effect, brightness=80)

    assert frame[0] == SUB_EFFECT
    assert frame[1] == 80
    assert frame[2] == effect


def test_effect_command_accepts_any_byte_symbol() -> None:
    """Effect sets are per-model, so the builder cannot police the symbol.

    EFFECT_IDS is only a fallback for unknown models, not a universal list.
    """
    assert build_effect_command(2, brightness=50)[2] == 2
    assert build_effect_command(17, brightness=50)[2] == 17
    with pytest.raises(ValueError, match="effect"):
        build_effect_command(256, brightness=50)

def test_effect_command_validates_brightness() -> None:
    with pytest.raises(ValueError, match="brightness"):
        build_effect_command(1, brightness=101)


@pytest.mark.parametrize("mode", [0, 1, 2, 3, 4])
def test_fan_command_covers_every_state(mode: int) -> None:
    frame = build_fan_command(mode)

    assert frame[0] == SUB_FAN
    assert frame[1] == mode


def test_fan_command_accepts_medium_speed() -> None:
    """Code 4 is Medium; the vendor app emits it between Low (2) and High (3)."""
    assert build_fan_command(4)[1] == 4


def test_fan_command_rejects_out_of_range() -> None:
    with pytest.raises(ValueError, match="fan"):
        build_fan_command(5)


def test_effect_command_carries_speed_in_byte_two() -> None:
    """The vendor app sends [brightness, symbol, speed]; byte 2 is not the id."""
    frame = build_effect_command(4, brightness=80, speed=2)

    assert frame[1] == 80
    assert frame[2] == 4
    assert frame[3] == 2


def test_status_response_round_trips_through_build_v2_command() -> None:
    """Anything the parser accepts must be something the builder can produce."""
    frame = build_v2_command(SUB_STATUS_CCT, 0x01, bytes([42, 45, 50, 0xFF]))
    reply = parse_status_response(frame)

    assert reply.brightness == 42
    assert reply.cct == 4500


def test_status_response_is_immutable() -> None:
    reply = parse_status_response(bytes.fromhex("a00a1b32ffff01f9"))
    with pytest.raises(Exception):
        setattr(reply, "brightness", 99)
    assert isinstance(reply, StatusResponse)
