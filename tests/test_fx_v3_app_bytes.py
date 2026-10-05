"""Newer-frame (``F7``) effects go out with the bytes the vendor app sends.

The library promises effects "at the vendor app's own defaults". The app's
initial values are its model classes' no-argument constructors, and some
callers transform a value before the builder writes it (Lightning, the
colour-block length, the ``gm`` byte). Each test below is the app's data bytes
for one effect the user has not adjusted, at 80 % brightness: the V3 frame
minus ``F7 len`` and the checksum.
"""

# derives-from: docs/apk/commands.md#f7-parameters-per-sub-type @37a0598748
# derives-from: docs/apk/commands.md#v3-frames-variable-length @13871f656d

from __future__ import annotations

import pytest
from godox_mesh_bt.protocol import (
    RainbowColorBlock,
    build_fx_command,
    build_fx_rainbow_command,
)


def _data(frame: bytes) -> bytes:
    assert frame[0] == 0xF7 and frame[1] == len(frame)
    return frame[2:-1]


@pytest.mark.parametrize(
    ("symbol", "name", "data"),
    [
        # FXFlashJson: speed 50, trigger 0, mode 0, option 0, optionValue 65;
        # gm is option == 0 ? 50 : 100.
        (5, "Flash", "5000 00 32 00 00 00 41ff 32"),
        # FXLightingJson: frequency 17, twinkling 7, temperature 65, sent as
        # frequency + 2 and twinkling + 1 (CEA:340).
        (6, "Lightning", "5000 01 13 00 08 41"),
        # FXFireworksJson: speed 10, ember 1.
        (12, "Firework", "5000 07 0a 01"),
        # FXBombJson: speed 50, ember 50, trigger 0, option 0, optionValue 65.
        (13, "Explosion", "5000 08 32 32 00 00 41ff 32"),
        # FXWeldJson: speed 50, option 0, optionValue 65.
        (14, "Welding", "5000 09 32 00 41ff 32"),
        # FXBrokenBulbJson and FXSosJson keep optionValue 50.
        (8, "Broken Bulb", "5000 03 32 00 32ff 32"),
        (16, "SOS", "5000 0b 00 32ff 32"),
        (10, "Candle", "5000 05 32"),
        # Colour blocks: colorLength 3 is sent as 4; no blocks, header alone.
        (2, "RGB Chase", "5000 10 32 00 04 00 ffffffffff 00"),
        (1, "RGB Flow", "5000 0f 32 00 04 ffffffffffff 00"),
        # Fade In's background: option 1, hue 0, sat 100.
        (0, "RGB Fade", "5000 0e 32 00 04 ffffffffffff 00 01000064"),
    ],
)
def test_an_unadjusted_effect_is_sent_as_the_app_sends_it(symbol, name, data) -> None:
    frame = build_fx_command(symbol, 80, effect_version=1)
    assert _data(frame) == bytes.fromhex(data), name


def test_gm_follows_the_option_as_the_app_callers_send_it() -> None:
    """Every caller passes ``option == 0 ? 50 : 100``; the model's own gm is unused."""
    hue = build_fx_command(5, 80, effect_version=1, option=1, option_value=300)
    assert _data(hue) == bytes.fromhex("5000 00 32 00 00 01 012c 64")


def test_an_explicit_speed_still_wins_over_the_effect_default() -> None:
    assert _data(build_fx_command(12, 80, speed=60, effect_version=1)) == bytes.fromhex("5000 07 3c 01")


def test_rainbow_is_laid_out_as_the_app_builder_writes_it() -> None:
    """``bb pt 13 pixelCount colorLength n speed direction`` + background
    ``temperature pile hue sat brightness`` + four bytes per block."""
    frame = build_fx_rainbow_command(
        80,
        pixel_count=1,
        color_length=1,
        speed=50,
        direction=0,
        background=RainbowColorBlock(temperature=56, pile=2, hue=120, saturation=90, brightness=70),
        blocks=(RainbowColorBlock(temperature=32, pile=1, hue=200, saturation=80),),
    )
    assert _data(frame) == bytes.fromhex("5000 13 01 01 01 32 00 38 02 78 5a 46 20 01 c8 50")
