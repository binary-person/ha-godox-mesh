"""Status readback against the record selector the hardware answers.

The end byte selects which record the Bluetooth chip returns (RB-05). An end
byte it does not recognise, such as the 0xFF padding, returns the previous reply
again (RB-07) -- which is what made an earlier investigation, seeing stale data,
wrongly conclude readback was impossible.
"""

# derives-from: RB-05 @e43ecad1bf
# derives-from: RB-07 @b15d1f8eda

from __future__ import annotations

from godox_mesh_bt.protocol import (
    build_status_ack,
    build_status_request,
    parse_status_response,
)


def test_status_request_selects_the_a0_record() -> None:
    """The end byte selects which record the light reports."""
    assert build_status_request().hex() == "fd01ffffffffa095"


# derives-from: TR-02 @cd25b95d1e
def test_status_ack_frame() -> None:
    """The E0 frame the Bluetooth chip sends the MCU; the phone never needs it (TR-02)."""
    assert build_status_ack(0xA0).hex() == "e0a0ffffffffffa7"


# derives-from: RB-03 @2dfd4353aa
def test_a_command_echo_is_a_copy_of_the_command_not_a_report() -> None:
    """The MCU's echo of an F0 command matches it by construction (RB-03).

    Captured after commanding 100% / 6500K. It keeps the command's tail
    (curve, tint, tenths), so it is not the light's report of its state.
    """
    status = parse_status_response(bytes.fromhex("a06441320000000c"))
    assert (status.brightness, status.cct) == (100, 6500)
    assert not status.is_report


def test_panel_written_frame_still_reports_brightness() -> None:
    """A record written by a physical panel change carries live brightness.

    Captured from an SL200III Bi after turning the light's own knob to 77%.
    """
    status = parse_status_response(bytes.fromhex("a04d3800ffff01f0"))
    assert status.brightness == 77


def test_panel_frames_across_a_sweep_all_report_live_brightness() -> None:
    """Every frame captured while the knob was turned tracks the real value."""
    captured = {
        "a01f3800ffff01b0": 31,
        "a02e3800ffff016a": 46,
        "a03f3800ffff0106": 63,
        "a04d3800ffff01f0": 77,
        "a00a3800ffff0100": 10,
        "a0053800ffff0124": 5,
    }
    for frame, brightness in captured.items():
        assert parse_status_response(bytes.fromhex(frame)).brightness == brightness


def test_colour_temperature_is_reported_as_received() -> None:
    """Whatever the light sends is parsed and returned, with no guessing.

    Two attempts at inferring "this colour temperature is stale" from the wire
    format both failed against hardware: keying off the 0xFF markers at bytes
    4-5 discarded good data on an SL60II Bi, and trusting nothing but command
    echoes required a source tag whose meaning is only known for two models.

    A wrong guess here is worse than no guess: it silently drops a correct value
    and the user has no setting that puts it back. Reporting what arrived leaves
    a wrong value visible, and the entry's colour-temperature option can switch
    it off. These frames are all real captures.
    """
    captured = {
        "a06441320000000c": 6500,  # SL200III Bi, commanded
        "a0141e320000006e": 3000,  # SL200III Bi, commanded
        "a04d3800ffff01f0": 5600,  # SL200III Bi, panel -- not its real setting
        # Two older captures recorded as SL60II Bi. Their ``ff ff 03`` tail was
        # never seen in the 2026-09-22 SL60II Bi record (reports end ``ff ff
        # 01``), so their provenance is uncertain; they stay as parse fixtures.
        "a0191f32ffff0358": 3100,
        "a01f4132ffff03dd": 6500,
    }
    for frame, cct in captured.items():
        assert parse_status_response(bytes.fromhex(frame)).cct == cct, frame


def test_brightness_is_parsed_from_every_captured_frame() -> None:
    """Brightness is byte 1 of the record, whatever wrote it."""
    assert parse_status_response(bytes.fromhex("a04d3800ffff01f0")).brightness == 77
    assert parse_status_response(bytes.fromhex("a01f4132ffff03dd")).brightness == 31
