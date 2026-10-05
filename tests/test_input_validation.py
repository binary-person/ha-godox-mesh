"""Values a frame cannot carry are refused before anything is sent.

AGENTS.md: validate user inputs before sending Bluetooth writes. A value that
wrapped into a byte, or was truncated before it was checked, would reach the
light as a different command.
"""

from __future__ import annotations

import math

import pytest

from godox_mesh_bt.protocol import (
    ColorBlock,
    RainbowColorBlock,
    build_cct_command,
    build_color_chip_command,
    build_fx_color_block_command,
    build_fx_command,
    build_selfie_cct_command,
    split_brightness,
)


WELDING = 14  # takes option and option_value


@pytest.mark.parametrize("brightness", [100.01, 100.9, -0.01, -0.5, math.nan, math.inf])
def test_brightness_outside_0_to_100_is_refused(brightness: float) -> None:
    with pytest.raises(ValueError, match="brightness"):
        split_brightness(brightness)
    with pytest.raises(ValueError, match="brightness"):
        build_cct_command(brightness, 5600)


@pytest.mark.parametrize(
    ("brightness", "expected"),
    [
        (0, (0, 0)),
        (100, (100, 0)),
        (42.7, (42, 7)),
        (0.05, (0, 1)),
        (0.15, (0, 2)),
        (0.25, (0, 3)),
        (42.15, (42, 2)),
        (99.96, (100, 0)),
        (99.94, (99, 9)),
    ],
)
def test_tenths_round_half_up(brightness: float, expected: tuple[int, int]) -> None:
    assert split_brightness(brightness) == expected


def test_older_frame_brightness_is_checked_before_it_is_truncated() -> None:
    with pytest.raises(ValueError, match="brightness"):
        build_fx_command(4, 100.5, speed=0)


@pytest.mark.parametrize("params", [{"trigger": 256}, {"trigger": -1}])
def test_a_newer_frame_parameter_that_does_not_fit_a_byte_is_refused(params) -> None:
    lightning = 6  # takes a trigger
    with pytest.raises(ValueError, match="trigger"):
        build_fx_command(lightning, 80, effect_version=1, **params)


def test_a_colour_temperature_option_value_must_fit_a_byte() -> None:
    with pytest.raises(ValueError, match="option_value"):
        build_fx_command(WELDING, 80, effect_version=1, option=0, option_value=300)


def test_a_hue_option_value_may_take_two_bytes() -> None:
    frame = build_fx_command(WELDING, 80, effect_version=1, option=1, option_value=300)
    assert bytes.fromhex("012c") in frame


@pytest.mark.parametrize("value", [-5, 70000])
def test_a_hue_option_value_must_fit_two_bytes(value: int) -> None:
    with pytest.raises(ValueError, match="option_value"):
        build_fx_command(WELDING, 80, effect_version=1, option=1, option_value=value)


def test_a_colour_block_effect_refuses_unknown_parameters() -> None:
    with pytest.raises(ValueError, match="bogus"):
        build_fx_color_block_command(1, 80, bogus=3)


@pytest.mark.parametrize("speed", [101, -1, 999])
def test_a_colour_block_speed_must_be_0_to_100(speed: int) -> None:
    with pytest.raises(ValueError, match="speed"):
        build_fx_color_block_command(1, 80, speed=speed)


def test_older_frame_effects_take_no_named_parameters() -> None:
    with pytest.raises(ValueError, match="parameters"):
        build_fx_command(4, 80, speed=1, effect_version=0, trigger=1)


def test_an_unknown_effect_version_is_refused() -> None:
    with pytest.raises(ValueError, match="effect_version"):
        build_fx_command(4, 80, speed=1, effect_version=2)


def test_speed_for_an_effect_without_one_is_ignored() -> None:
    """Documented, not refused: Home Assistant sends the clamped gear, 0, for these."""
    lightning = 6
    assert build_fx_command(lightning, 80, speed=0, effect_version=1) == build_fx_command(
        lightning, 80, effect_version=1
    )


@pytest.mark.parametrize(
    "block",
    [
        ColorBlock(option=1, value=70000, saturation=50),
        ColorBlock(option=0, value=256, saturation=50),
        ColorBlock(option=1, value=100, saturation=101),
        ColorBlock(option=3, value=100, saturation=50),
    ],
)
def test_a_colour_block_that_does_not_fit_is_refused(block: ColorBlock) -> None:
    with pytest.raises(ValueError):
        block.to_bytes()


def test_a_rainbow_block_that_does_not_fit_is_refused() -> None:
    with pytest.raises(ValueError):
        RainbowColorBlock(hue=70000).to_bytes()


@pytest.mark.parametrize("kelvin", [50, 99, 25600])
def test_selfie_colour_temperature_is_checked(kelvin: int) -> None:
    with pytest.raises(ValueError, match="CCT"):
        build_selfie_cct_command(50, kelvin)


@pytest.mark.parametrize(
    "kwargs",
    [
        {"number": -1},
        {"number": 70000},
        {"brand": 300},
        {"sub_brand": 300},
        {"version": 7},
        {"version": -1},
    ],
)
def test_gel_fields_are_checked(kwargs) -> None:
    args = {"brand": 1, "number": 5, "sub_brand": 0, "version": 2} | kwargs
    with pytest.raises(ValueError):
        build_color_chip_command(80, **args)
