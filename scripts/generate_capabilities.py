#!/usr/bin/env python3
"""Regenerate ``custom_components/godox_mesh/ir/capabilities.json`` from Godox's own product catalogue.

The integration gives each light the right controls from data rather than from
per-model code, so this table is the only thing that needs to change when Godox
ships a new light. Run it against a fresh catalogue snapshot and commit the
result::

    uv run python scripts/generate_capabilities.py

It reads the committed catalogues under ``ir/`` by default, so the
table is reproducible from a clean checkout. To rebuild from a fresh download
instead, refresh those artifacts first::

    uv run python scripts/refresh_catalogues.py

Where each field comes from
---------------------------
``min_kelvin`` / ``max_kelvin``
    ``colorTemp``. Equal values mean a fixed-daylight light, which the
    integration renders with no colour-temperature control at all.
``fan_modes``
    ``fanSpeedModes`` -- a *list* of modes with wire codes and localised names.
    It is empty for most of the range. An earlier version of this table read a
    ``hasFan`` field that does not exist in the catalogue, and so marked every
    single model as having a fan.
``effects``
    ``effectType`` gives the catalogue effect ids a model ships. The wire
    symbol is the id **minus one** (FX-01): the vendor app's older effect
    screen sends ``getSymbol() - 1`` in ``F3``, and its newer one uses the id
    minus one as the ``FxSymbolType`` that picks the ``F7`` builder, whose own
    sub-type is what goes on the wire (docs/apk/commands.md, "``F7`` parameters
    per sub-type"); ML100R, for one, acts on ``F7`` selectors 0-13
    (docs/firmware/mcu/c1.md, "ML100R: the ``F7`` selectors it takes"). Names
    come from the vendor app's two ``findFxIconOrNameRes`` tables, selected by
    ``effectVersion`` and keyed by the catalogue id
    (docs/apk/commands.md, "Catalogue code tables").
``battery``
    ``batteryType``, an *integer* where 0 means mains-only.
``chip``
    Which of the three mesh firmware images Godox serves the model.
``modes``
    ``modeType`` -- the vendor app's own list of control modes for a model, and
    the authoritative answer to "is this light full-colour?". See
    :data:`_MODE_NAMES`. These fields were absent from the first version of
    this table, which is why the integration once shipped colour-temperature-only
    entities for every model that does HSI.
``gm_min`` / ``gm_max``
    ``greenMagenta``. Equal values (usually 0/0) mean no tint control.
``rgb_display`` / ``rgb_channels``
    ``rgbDisplay`` decides the wire format for direct channel control -- 0 is
    one byte per channel, 1 and 2 are sixteen-bit values scaled to 0-1000.
    ``rgb`` says which channel layouts the model accepts; see
    :data:`_RGB_LAYOUTS`.
``brightness_steps``
    ``luminance``: 100 for whole-percent brightness, 1000 for tenths.
``while_off``
    Not from the catalogue: what a light switched off with ``FE 01`` does
    with a command (PW-05), from its MCU family in
    ``docs/firmware/mcu-families.json`` -- the frames (first bytes; ``FC``
    for any register write) that turn it on, and those that light it while
    it stays off internally (the UL150Bi II, PW-06). ``null`` where the
    family is unknown: most models, whose MCU image is not published.
``boots_on``
    Not from the catalogue either: whether a light that loses mains power
    comes back on by itself (ST-05) -- its image's own ``boots_on`` in
    ``docs/firmware/mcu-families.json`` where the image is an exception
    (RS100Bi, RS100R and ML40Bi wait for the power key; ML100Bi depends on a
    saved option), else its family's. ``null`` where the family is unknown or
    the answer depends on something outside the firmware.
"""

# produces: custom_components/godox_mesh/ir/capabilities.json
# produces: custom_components/godox_mesh/ir/color_chips.json
# derives-from: ir/product-catalogue.json
# derives-from: ir/firmware-coverage.json
# derives-from: ir/color-chips.json
# derives-from: docs/consolidated/models/model-notes.json
# derives-from: docs/firmware/mcu-families.json

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

# derives-from: docs/apk/commands.md#catalogue-code-tables @4350935c50
# Effect names from the vendor app (ConfigConstKt.findFxIconOrNameRes), keyed
# by catalogue effect id. EffectVersion 0 is the older table, 1 the newer.
_FX_NAMES: dict[int, dict[int, str]] = {
    0: {
        1: "RGB Cycle", 2: "Flash Light", 3: "Party", 4: "Lightning",
        5: "Broken Bulb", 6: "TV", 7: "Candle", 8: "Fire", 9: "Firework",
        10: "Police Car", 11: "Firetruck", 12: "Ambulance", 13: "Music",
        14: "SOS", 15: "Strong Light",
    },
    1: {
        1: "RGB Fade", 2: "RGB Flow", 3: "RGB Chase", 4: "RGB Cycle",
        5: "Party", 6: "Flash Light", 7: "Lightning", 8: "Cloudy",
        9: "Broken Bulb", 10: "TV", 11: "Candle", 12: "Fire", 13: "Firework",
        14: "Explosion", 15: "Welding", 16: "Police Car", 17: "SOS",
        18: "Music", 19: "Px Candle", 20: "Px Fire",
    },
}


# derives-from: docs/apk/commands.md#catalogue-code-tables @4350935c50
#: ``modeType`` codes, from the vendor app's ``getSceneModeTypeList``. Note
#: that **8 is absent there too**: the app's own dispatch has no branch for it,
#: so the models that list it get nothing from it. It is carried through
#: here as an unnamed code rather than silently dropped.
_MODE_NAMES: dict[int, str] = {
    1: "cct",
    4: "hsi",
    5: "rgb",
    6: "color_chip",
    7: "xy",
    9: "effects",
    16: "cct_selfie",
    17: "electronic_control",
    1000: "pixel_user",
    1001: "pixel_system",
    1002: "pixel_studio",
}

# derives-from: docs/apk/commands.md#catalogue-code-tables @4350935c50
#: ``rgb`` codes to the channel layouts they accept, from the vendor app's
#: ``allRgbModes``. ``RGBW`` is red/green/blue/white; ``RGBWW`` adds a second,
#: warm white; ``RGBACL`` is red/green/blue plus amber, cyan and lime.
_RGB_LAYOUTS: dict[int, tuple[str, ...]] = {
    1: ("RGBW",),
    2: ("RGBW", "RGBWW", "RGBACL"),
    3: ("RGBW", "RGBWW"),
    4: ("RGBW", "RGBACL"),
    5: ("RGBWW",),
    6: ("RGBWW", "RGBACL"),
    7: ("RGBACL",),
}


def _as_int(value: object) -> int | None:
    """Coerce a catalogue field to an int, or None.

    The catalogue types the same field differently between models -- integers
    for some, decimal strings for others -- so nothing may assume either.
    """
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _modes(product: dict) -> list[str]:
    """Named control modes a model offers, in the catalogue's own order."""
    out: list[str] = []
    for raw in product.get("modeType") or []:
        code = _as_int(raw)
        if code is None:
            continue
        name = _MODE_NAMES.get(code, f"mode_{code}")
        if name not in out:
            out.append(name)
    return out


def _options(product: dict, field: str) -> list[dict]:
    """Wire codes and English names for one of the catalogue's option lists.

    ``controlMode``, ``smoothness`` and ``frequency`` all share a shape: a list
    of ``{code, nameEn, ...}`` that is empty on most models. The English names
    are used as-is here, unlike the fan's, which needed correcting.
    """
    out: list[dict] = []
    for option in product.get(field) or []:
        code = _as_int(option.get("code"))
        if code is None:
            continue
        name = (option.get("nameEn") or "").strip() or f"Mode {code}"
        out.append({"code": code, "name": name})
    return out


def _rgb_channels(product: dict) -> list[str]:
    """Channel layouts a model accepts for direct colour control."""
    return list(_RGB_LAYOUTS.get(_as_int(product.get("rgb")) or 0, ()))


#: Godox's catalogue spells the same suffixes several ways -- mostly "Bi", but
#: also "BI" and "bi", and "mini" alongside "Air" and "Pro". These are the
#: model names shown in the config flow's picker, so the inconsistency is
#: user-visible. Normalise to the dominant spelling rather than inventing one.
_NAME_FIXES = {
    "bi": "Bi",
    "BI": "Bi",
    "mini": "Mini",
}


def _tidy_name(name: str | None) -> str | None:
    """Normalise a product name's suffix capitalisation."""
    if not name:
        return name
    out = name
    for wrong, right in _NAME_FIXES.items():
        # Preceded by an alphanumeric ("SL150IIIbi") or a space ("LC500 mini"),
        # and ending on a word boundary, so a word like "Bianco" would survive.
        out = re.sub(rf"(?<=[0-9A-Za-z ]){re.escape(wrong)}\b", right, out)
    return out


def _has_battery(product: dict) -> bool:
    """Whether the model runs on a battery.

    ``batteryType`` is an integer in the catalogue, 0 meaning mains-only. It is
    easy to get this wrong by comparing against the *string* "0", which is true
    for every model and marks the whole range as battery-powered.
    """
    raw = product.get("batteryType")
    if isinstance(raw, bool) or raw is None:
        return False
    try:
        return int(raw) != 0
    except (TypeError, ValueError):
        return False


#: Accepted alternative keys, so a renamed artifact field does not silently
#: yield an empty table -- which is exactly what happened once.
_ALIASES = {"firmware": ("bluetooth",), "products": ("data",)}


def _entries(blob: Any, key: str) -> list[dict]:
    """Return the records from either artifact shape.

    The committed catalogues under ``ir/`` nest their records
    under a named key beside provenance fields; a raw API response nests them
    under ``data``. Both are accepted so the table can be regenerated either
    from the committed snapshot or from a fresh download.
    """
    if isinstance(blob, list):
        return blob
    if isinstance(blob, dict):
        for candidate in (key, *_ALIASES.get(key, ()), "data"):
            records = blob.get(candidate)
            if isinstance(records, list):
                return records
    return []


def _chip_by_radio_id(firmware: object) -> dict[str, str]:
    """Map each radioId to its mesh chip family."""
    out: dict[str, str] = {}
    for entry in _entries(firmware, "firmware"):
        if entry.get("category") not in (None, "BTF"):
            continue
        # The image's name starts with its chip: LK8620_MESH_GD_v000066_....bin
        name = entry.get("firmwareName", "")
        chip = name.split("_", 1)[0] if "_MESH_" in name else None
        if not chip:
            continue
        for rid in entry.get("supportRadioIds") or []:
            out[rid.upper()] = chip
    return out


# derives-from: FX-01 @6d4159c3ef
def _effects(product: dict) -> list[dict]:
    """Wire symbols and names for the effects a model ships (symbol = id - 1 on both frames, FX-01)."""
    version = product.get("effectVersion")
    names = _FX_NAMES.get(1 if version == 1 else 0, {})
    out: list[dict] = []
    for entry in sorted(
        product.get("effectType") or [], key=lambda e: e.get("orderNum") or 0
    ):
        raw = entry.get("name")
        if not str(raw).isdigit():
            continue
        eid = int(raw)
        if eid < 1:
            continue
        out.append(
            {
                "symbol": eid - 1,
                "name": names.get(eid, f"Effect {eid}"),
                # 'gear' is how many speed steps the effect offers.
                "gears": int(entry["gear"]) if str(entry.get("gear", "")).isdigit() else 1,
            }
        )
    return out


def _fan_modes(product: dict) -> list[dict]:
    """Wire codes and names for a model's fan, empty when it has no fan."""
    # The catalogue's own English names are shouty and inconsistent ("OFF",
    # "Lowspeed"), so tidy the known codes and fall back to the catalogue for
    # anything unrecognised.
    #
    # Code 0 is rendered "Silent" here, deliberately differing from the
    # catalogue's English "OFF". Its other eight languages all say *mute*
    # (zh 静音, ko 무음, de Stummschaltung, es Silencio, fr Silencieux,
    # it Mut, ja ミュート), and Chinese is the source language, so "OFF" is a
    # bad translation. It is also the dangerous direction to get wrong: "Off"
    # on a several-hundred-watt fixture reads as "stop the cooling fan", which
    # is not what the light does.
    #
    # Note the vendor app *does* show the catalogue's English, so an English
    # user of the Godox app sees "OFF" where this shows "Silent". That is a
    # deliberate divergence, not a match.
    # derives-from: src/godox_mesh_bt/protocol.py::FAN_MODE_NAMES @a418821151
    tidy = {0: "Silent", 1: "Automatic", 2: "Low", 4: "Medium", 3: "High"}
    modes = product.get("fanSpeedModes") or []
    out = [
        {
            "code": m["code"],
            "name": tidy.get(m["code"]) or m.get("nameEn") or f"Mode {m['code']}",
        }
        for m in modes
        if isinstance(m.get("code"), int)
    ]
    # Present them in a sensible order rather than the catalogue's: Silent
    # first, then Automatic, then ascending speed (2 Low, 4 Medium, 3 High).
    order = {0: 0, 1: 1, 2: 2, 4: 3, 3: 4}
    return sorted(out, key=lambda m: order.get(m["code"], 99))


#: Reference types to the sub-brand code the V3+ colour-chip frame carries,
#: decoded from the vendor app's ``ColorChipJson.getSubBrandCommand``; the
#: library's copy is what goes on the wire, so the two must agree
#: (tests/test_capabilities_generator.py). The frame's 16-bit number is the
#: gel's sortNum (GL-02); on this wider frame the MG1200R ignores it and names
#: the gel by this sub-brand and the 1-byte number instead (GL-02).
# derives-from: src/godox_mesh_bt/protocol.py::COLOR_CHIP_SUB_BRAND @658c9ec51f
# derives-from: src/godox_mesh_bt/protocol.py::color_chip_brand_code @a8f9568612
# derives-from: GL-02 @385af753a1
# derives-from: docs/apk/commands.md#catalogue-code-tables @4350935c50
_CHIP_SUB_BRAND = {
    "COR.": 0, "CAL.": 1, "COLOR.": 1, "SPC.": 2,
    "600": 2, "CINE.": 3, "COS.": 3, "700": 4,
}


def _chip_label(chip: dict) -> str:
    """A name a user can pick a gel by.

    The catalogue's own number is what the gel is called on the physical
    filter, so it leads. ``colorName`` is filled in for some entries and empty
    for most, and ``referenceType`` distinguishes the sub-catalogues a brand is
    split into from version 3 onwards.
    """
    parts = [chip.get("brandSeries") or "?"]
    if reference := (chip.get("referenceType") or ""):
        parts.append(reference)
    parts.append(str(chip.get("colorNum") or chip.get("sortNum", 0)))
    label = " ".join(parts)
    if name := (chip.get("colorName") or "").strip():
        label = f"{label} {name}"
    return label


def _color_chips(path: Path) -> dict[str, list[dict]]:
    """Gel options grouped by catalogue version, with their wire fields.

    A model's ``colorChipVersion`` picks the group; within it a gel is named on
    the wire by a brand code and its ``sortNum``, which is what the app's own
    lookup uses as the number.
    """
    if not path.exists():
        print(f"  no gel catalogue at {path} -- skipping colour chips")
        return {}
    raw = json.loads(path.read_text())
    out: dict[str, list[dict]] = {}
    # Godox ships every V1 and V2 gel twice, byte for byte, so options are
    # deduplicated on what actually goes on the wire rather than on the label.
    seen: dict[str, dict[tuple[int, int, int], str]] = {}
    for chip in _entries(raw, "chips"):
        version = str(_as_int(chip.get("colorChipVersion")) or 0)
        series = chip.get("brandSeries") or ""
        wire = (
            1 if series.split("/")[0] == "L-GEL" else 0,
            _as_int(chip.get("sortNum")) or 0,
            _CHIP_SUB_BRAND.get(chip.get("referenceType") or "", 0),
        )
        if wire in seen.setdefault(version, {}):
            continue
        label = _chip_label(chip)
        # A Home Assistant select addresses an option by its text, so two
        # different gels may not share one. Nothing in the catalogue collides
        # today; this keeps a future one reachable rather than silently lost.
        taken = set(seen[version].values())
        if label in taken:
            suffix = 2
            while f"{label} ({suffix})" in taken:
                suffix += 1
            label = f"{label} ({suffix})"
        seen[version][wire] = label
        out.setdefault(version, []).append(
            {
                "label": label,
                "brand": wire[0],
                "number": wire[1],
                "sub_brand": wire[2],
            }
        )
    return out


# derives-from: PW-05 @83da0ab41e
# derives-from: PW-06 @4d2bf55cdd
def _while_off_by_radio_id(families: dict) -> dict[str, dict | None]:
    """Each audited model's family's ``while_off``, keyed by radioId.

    A model's family comes from its published MCU image (``images``) or, for
    lights whose image is not served, from its board (``boards``); the
    family's ``while_off`` says which frames turn a light switched off with
    ``FE 01`` on, and which light it while it stays off internally (PW-05,
    PW-06). A model in neither list has no entry: its family is unknown.
    """
    kinds = families.get("families") or {}
    out: dict[str, dict | None] = {}
    for section in ("images", "boards"):
        for rid, entry in (families.get(section) or {}).items():
            behaviour = (kinds.get(entry.get("family")) or {}).get("while_off")
            out[rid.upper()] = (
                None
                if behaviour is None
                else {
                    "turns_on": sorted(behaviour.get("turns_on") or []),
                    "lit_stays_off": sorted(behaviour.get("lit_stays_off") or []),
                }
            )
    return out


# derives-from: ST-05 @a965c71b40
def _boots_on_by_radio_id(families: dict) -> dict[str, bool | None]:
    """Whether each audited model comes back on after a power cut, keyed by radioId.

    The flag ``FE`` sets is never saved, so a light switched off with it boots
    on, in its saved state -- unless its firmware waits for the power key or
    decides from something it does not save (ST-05). An ``images`` or
    ``boards`` entry's own ``boots_on`` wins over its family's; a model in
    neither list has no entry: its family is unknown.
    """
    kinds = families.get("families") or {}
    out: dict[str, bool | None] = {}
    for section in ("images", "boards"):
        for rid, entry in (families.get(section) or {}).items():
            family = kinds.get(entry.get("family")) or {}
            out[rid.upper()] = entry["boots_on"] if "boots_on" in entry else family.get("boots_on")
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument(
        "--products",
        type=Path,
        default=Path("ir/product-catalogue.json"),
        help="filtered product catalogue (default: the committed artifact)",
    )
    ap.add_argument(
        "--firmware",
        type=Path,
        default=Path("ir/firmware-coverage.json"),
        help="firmware coverage (default: the committed artifact)",
    )
    ap.add_argument(
        "--output",
        type=Path,
        default=Path("custom_components/godox_mesh/ir/capabilities.json"),
    )
    ap.add_argument(
        "--color-chips",
        type=Path,
        default=Path("ir/color-chips.json"),
        help="gel catalogue (default: the committed artifact)",
    )
    ap.add_argument(
        "--color-chip-output",
        type=Path,
        default=Path("custom_components/godox_mesh/ir/color_chips.json"),
    )
    ap.add_argument(
        "--notes",
        type=Path,
        default=Path("docs/consolidated/models/model-notes.json"),
        help="hand-written per-model notes, source of readback/CCT defaults",
    )
    ap.add_argument(
        "--families",
        type=Path,
        default=Path("docs/firmware/mcu-families.json"),
        help="MCU families, source of what a command received while off does "
        "and of whether a light boots on",
    )
    args = ap.parse_args()

    products = _entries(json.loads(args.products.read_text()), "products")
    chips = _chip_by_radio_id(json.loads(args.firmware.read_text()))
    # Per-model default settings, from the curated verified-findings file. A
    # model without an entry falls back to readback off / poll_cct on.
    notes = json.loads(args.notes.read_text()) if args.notes.exists() else {}
    defaults = {
        rid.upper(): entry.get("defaults", {})
        for rid, entry in notes.items()
        if not rid.startswith("_") and isinstance(entry, dict)
    }
    # The same file's `notes` text, surfaced on the config flow's settings step
    # so a model's pre-filled defaults come with the reason behind them.
    note_text = {
        rid.upper(): str(entry.get("notes") or "")
        for rid, entry in notes.items()
        if not rid.startswith("_") and isinstance(entry, dict)
    }

    while_off = _while_off_by_radio_id(json.loads(args.families.read_text()))
    boots_on = _boots_on_by_radio_id(json.loads(args.families.read_text()))

    table: dict[str, dict] = {}
    skipped: list[str] = []
    for product in products:
        rid = (product.get("radioId") or "").upper()
        # `chips` is the set of radioIds a mesh firmware image actually serves,
        # confirmed by a per-radioId sweep of Godox's firmware API
        # (nocommit/api/btf-per-radioid-verification.json). A model absent from it is
        # Bluetooth but *not* mesh: `hasBtFirmware` is true for those too, so it
        # cannot be the test. The app has no mesh scan signature, handshake or
        # protocol for them, so this integration cannot reach them -- see
        # docs/consolidated/models/model-support.md "What this integration cannot reach".
        if not rid or rid not in chips:
            continue
        ct = product.get("colorTemp") or {}
        # The catalogue is inconsistently typed: most models give integers, but
        # some give the same numbers as strings ("1800"/"10000"). An earlier
        # isinstance(int) check silently dropped those, and both happened to be
        # 1800-10000 K models -- the widest range in the range -- which then
        # fell back to a default narrower than the light actually is.
        lo, hi = _as_int(ct.get("min")), _as_int(ct.get("max"))
        if lo is None or hi is None or lo > hi:
            skipped.append(f"{rid} {product.get('productName')}")
            continue
        battery = _has_battery(product)
        fan_modes = _fan_modes(product)
        gm = product.get("greenMagenta") or {}
        gm_lo, gm_hi = _as_int(gm.get("min")) or 0, _as_int(gm.get("max")) or 0
        table[rid] = {
            "name": _tidy_name(product.get("productName")),
            "min_kelvin": lo,
            "max_kelvin": hi,
            "fan_modes": fan_modes,
            "battery": battery,
            "chip": chips[rid],
            "effects": _effects(product),
            # Which effect frame the model takes. 0 is the eight-byte 0xF3
            # command, 1 the V3 0xF7 one with a per-effect selector; they are
            # not interchangeable. Every effectVersion 1 model reports
            # `gear: 0`, so the older generation's step count does not apply
            # to them -- their speed is a 0-100 value instead.
            "effect_version": 1 if product.get("effectVersion") == 1 else 0,
            "modes": _modes(product),
            "gm_min": gm_lo,
            "gm_max": gm_hi,
            # Which gel catalogue and frame this model uses. Only meaningful
            # when 'color_chip' is in `modes`.
            "color_chip_version": _as_int(product.get("colorChipVersion")) or 0,
            # The vendor app's "more settings" screen. Control mode and mains
            # frequency travel in one command, which is why the catalogue lists
            # the same models under both.
            "control_modes": _options(product, "controlMode"),
            "frequencies": _options(product, "frequency"),
            "smoothness_modes": _options(product, "smoothness"),
            # Whether the light recognises a motorised accessory bolted to it.
            "attachment": bool(product.get("attachmentSupport")),
            # A second, narrower colour-temperature range on its own command.
            # Equal bounds -- almost every model -- mean it has none.
            "selfie_min_kelvin": _as_int(ct.get("selfieMin")) or 0,
            "selfie_max_kelvin": _as_int(ct.get("selfieMax")) or 0,
            "rgb_display": _as_int(product.get("rgbDisplay")) or 0,
            "rgb_channels": _rgb_channels(product),
            # 100 or 1000; anything else is treated as whole percent.
            "brightness_steps": 1000 if _as_int(product.get("luminance")) == 1000 else 100,
            # Whether the vendor app offers a dimming-curve choice on this
            # model's colour-temperature screen (``dimmingCurveMode`` 1). The
            # integration offers the same choice as a select (ST-11).
            "dimming_curve": _as_int(product.get("dimmingCurveMode")) == 1,
            # What a light switched off with FE 01 does with a command, from
            # its MCU family (PW-05); None where the family is unknown.
            "while_off": while_off.get(rid),
            # Whether a light that loses mains power comes back on by itself,
            # from its MCU image or family (ST-05); None where unknown.
            "boots_on": boots_on.get(rid),
            # Out-of-the-box readback/polling defaults from verified findings
            # (docs/consolidated/models/model-notes.json). Fallback: readback
            # off, colour-temperature polling on. model-notes.json may set only
            # these two (tests/test_capabilities_generator.py).
            "readback_default": bool(defaults.get(rid, {}).get("readback", False)),
            "poll_cct_default": bool(defaults.get(rid, {}).get("poll_cct", True)),
            # A one-line known quirk shown on the settings step, from the same
            # curated file. Empty for models without a note.
            "note": note_text.get(rid, ""),
        }

    if not table:
        sys.exit(
            "refusing to write an empty capability table -- the inputs parsed to "
            "nothing. Check that the artifact keys still match (see _ALIASES)."
        )

    ordered = {k: dict(sorted(v.items())) for k, v in sorted(table.items())}
    # Provenance in the file itself: opening it should say where it came from
    # and how to rebuild it, without having to find this script first. The key
    # is underscore-prefixed so it cannot collide with a 4-hex radioId.
    document = {
        "_generated_by": "scripts/generate_capabilities.py",
        "_inputs": [
            str(args.products), str(args.firmware), str(args.color_chips), str(args.notes),
            str(args.families),
        ],
        "_note": (
            "Generated -- do not hand-edit. Regenerate with "
            "`uv run python scripts/generate_capabilities.py`."
        ),
        **ordered,
    }
    args.output.write_text(json.dumps(document, indent=1, sort_keys=True) + "\n")
    chips = _color_chips(args.color_chips)
    if chips:
        args.color_chip_output.write_text(
            json.dumps(
                {
                    "_generated_by": "scripts/generate_capabilities.py",
                    "_inputs": [str(args.color_chips)],
                    "_note": (
                        "Generated -- do not hand-edit. One entry per gel, "
                        "grouped by the catalogue version a model reports."
                    ),
                    "versions": chips,
                },
                indent=1,
                ensure_ascii=False,
            )
            + "\n"
        )
        print(
            f"wrote {args.color_chip_output} with "
            + ", ".join(f"v{k}: {len(v)}" for k, v in sorted(chips.items()))
        )

    def count(predicate) -> int:
        return sum(1 for v in table.values() if predicate(v))

    print(f"wrote {args.output} with {len(table)} models")
    print(f"  with a fan       : {count(lambda v: v['fan_modes'])}")
    print(f"  with effects     : {count(lambda v: v['effects'])}")
    print(f"    older 0xF3 frame: {count(lambda v: v['effects'] and not v['effect_version'])}")
    print(f"    newer 0xF7 frame: {count(lambda v: v['effects'] and v['effect_version'])}")
    print(f"  battery-capable  : {count(lambda v: v['battery'])}")
    print(f"  HSI              : {count(lambda v: 'hsi' in v['modes'])}")
    print(f"  direct RGB       : {count(lambda v: 'rgb' in v['modes'])}")
    print(f"  CIE xy           : {count(lambda v: 'xy' in v['modes'])}")
    print(f"  green/magenta    : {count(lambda v: v['gm_min'] != v['gm_max'])}")
    print(f"  0.1% brightness   : {count(lambda v: v['brightness_steps'] == 1000)}")
    print(f"  colour chip      : {count(lambda v: 'color_chip' in v['modes'])}")
    print(f"  control mode     : {count(lambda v: v['control_modes'])}")
    print(f"  smoothness       : {count(lambda v: v['smoothness_modes'])}")
    print(f"  accessory toggle : {count(lambda v: v['attachment'])}")
    print(f"  selfie CCT       : {count(lambda v: v['selfie_min_kelvin'] != v['selfie_max_kelvin'])}")
    if skipped:
        print(f"  skipped (bad colorTemp): {len(skipped)} -> {', '.join(skipped[:6])}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
