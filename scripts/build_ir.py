"""Build ir/models.json: every model, what it takes, and where each conclusion stands on it.

The one place the sources that describe a model are joined. Downstream reads
this file, never the sources: docs/consolidated/models/models.md and
docs/consolidated/standing.md are rendered from it
(scripts/generate_model_support.py).

Run from the repository root::

    uv run python scripts/build_ir.py

``tests/test_ir.py`` rebuilds it into a temporary file and fails if the
committed one differs.
"""

# produces: ir/models.json
# derives-from: custom_components/godox_mesh/ir/capabilities.json
# derives-from: custom_components/godox_mesh/ir/color_chips.json
# derives-from: ir/firmware-coverage.json
# derives-from: docs/firmware/mcu-families.json
# derives-from: docs/consolidated/models/model-notes.json
# derives-from: ir/product-catalogue.json
# derives-from: docs/consolidated/protocol.md
# derives-from: docs/live
# derives-from: src/godox_mesh_bt/protocol.py

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

from godox_mesh_bt.protocol import FX_V3_COLOR_BLOCK

REPO = Path(__file__).resolve().parents[1]
CAPS = REPO / "custom_components" / "godox_mesh" / "ir" / "capabilities.json"
CHIPS = REPO / "custom_components" / "godox_mesh" / "ir" / "color_chips.json"
COVERAGE = REPO / "ir" / "firmware-coverage.json"
FAMILIES = REPO / "docs" / "firmware" / "mcu-families.json"
NOTES = REPO / "docs" / "consolidated" / "models" / "model-notes.json"
CATALOGUE = REPO / "ir" / "product-catalogue.json"
PROTOCOL = REPO / "docs" / "consolidated" / "protocol.md"
LIVE = REPO / "docs" / "live"
OUT = REPO / "ir" / "models.json"

CONCLUSION = re.compile(r"^#### ([A-Z]{2}-\d{2}) (.+)$", re.MULTILINE)
APPLIES = re.compile(r"\*\*Applies to:\*\*\s*`([^`]+)`")
FRAMES = re.compile(r"\*\*Frames:\*\*\s*(.+)")
EVIDENCE = re.compile(r"<!-- derives-from: docs/(firmware|apk|public-api|live)/")
RECORD_HEAD = re.compile(r"<!-- live-record radioId=([0-9A-F]{4}) -->")
RESULT_ROW = re.compile(r"^\| \[([A-Z]{2}-\d{2})\]\([^)]*\) \| ([a-z]+) \|", re.MULTILINE)
SCOPE_KEYS = {"bt", "mcu", "effect", "gel", "model"}


# -- models ------------------------------------------------------------------------

def not_in_ha(caps: dict) -> list[str]:
    """Vendor-app features this integration does not expose, for one model.

    From its capability-table entry (scripts/generate_capabilities.py names the
    mode codes and carries the catalogue fields). Each is listed in
    docs/consolidated/models/model-support.md#not-implemented-and-why.
    """
    modes = caps.get("modes") or []
    out = []
    if "electronic_control" in modes:
        out.append("motorised accessory")  # a separate device -- see model-support.md
    if any(m.startswith("pixel_") for m in modes):
        out.append("pixel animations")  # LT1; library only
    if "color_chip" in modes:
        # The app's 3200 K / 5600 K base from its V2 (catalogue 1) up, and the hue
        # and saturation offsets on V3 (catalogue 2) only (apk/commands.md, gels).
        version = caps.get("color_chip_version", 0)
        if version >= 1:
            out.append("gel base")
        if version == 2:
            out.append("gel offsets")
    if caps.get("effect_version") == 1 and any(
        e["symbol"] in FX_V3_COLOR_BLOCK for e in caps.get("effects") or []
    ):
        # RGB Fade, Flow, Chase are offered, with the app's initial parameters and
        # no colour blocks; the blocks themselves cannot be chosen.
        out.append("colour-block colours")
    return out


def bt_chips() -> list[str]:
    """The mesh chips Godox serves an image for, from the firmware coverage."""
    return sorted({chip_of(i["firmwareName"]) for i in json.loads(COVERAGE.read_text())["bluetooth"]})


def chip_of(firmware_name: str) -> str:
    """The mesh chip an image is for: its name starts with it (``LK8620_MESH_…``)."""
    return firmware_name.split("_", 1)[0]


def load_models() -> dict[str, dict]:
    caps = {k: v for k, v in json.loads(CAPS.read_text()).items() if isinstance(v, dict)}
    chips = {v: len(c) for v, c in json.loads(CHIPS.read_text())["versions"].items()}
    coverage = json.loads(COVERAGE.read_text())
    families = json.loads(FAMILIES.read_text())
    notes = {k: v for k, v in json.loads(NOTES.read_text()).items() if not k.startswith("_")}
    models: dict[str, dict] = {}
    for rid, c in sorted(caps.items()):
        modes = set(c.get("modes") or [])
        lo, hi = c.get("min_kelvin"), c.get("max_kelvin")
        models[rid] = {
            "radio_id": rid,
            "name": c.get("name") or rid,
            "bluetooth": [],
            "mcu": None,
            "selectors": {
                "effect_version": c.get("effect_version", 0) if c.get("effects") else None,
                "color_chip_version": c.get("color_chip_version", 0) if "color_chip" in modes else None,
                "rgb_display": c.get("rgb_display", 0) if "rgb" in modes else None,
                "has_tint": c.get("gm_min") != c.get("gm_max"),
            },
            "kinds": {
                "cct": [lo, hi] if lo and hi and lo != hi else None,
                "tint": c.get("gm_max") if c.get("gm_min") != c.get("gm_max") else None,
                "hsi": "hsi" in modes,
                "effects": len(c.get("effects") or []),
                "gels": chips.get(str(c.get("color_chip_version", 0)), 0) if "color_chip" in modes else 0,
                "xy": "xy" in modes,
                "fan_modes": len(c.get("fan_modes") or []),
            },
            "verified": bool((notes.get(rid) or {}).get("verified")),
            "not_in_ha": not_in_ha(c),
            "overrides": {
                "defaults": (notes.get(rid) or {}).get("defaults") or {},
                "note": ((notes.get(rid) or {}).get("notes") or "").strip(),
            },
            "discrepancies": [],
        }
    for image in coverage["bluetooth"]:
        chip = chip_of(image["firmwareName"])
        for rid in image["supportRadioIds"]:
            if rid in models:
                models[rid]["bluetooth"].append(chip)
    for rid, img in families["images"].items():
        if rid in models:
            models[rid]["mcu"] = {"family": img["family"], "membership": img["membership"],
                                  "source": f"published image {img.get('firmware', img['image_name'])}"}
    for rid, board in families["boards"].items():
        if rid in models:
            models[rid]["mcu"] = {"family": board["family"], "membership": board.get("membership"),
                                  "source": f"{board['part']}, {board['source']}"}
    for item in families.get("vendor_discrepancies", []):
        if item["radioId"] in models:
            models[item["radioId"]]["discrepancies"].append(item["what"])
    return models


def attributes(model: dict) -> dict[str, set[str]]:
    """The values an Applies-to term is matched against."""
    s = model["selectors"]
    return {
        "model": {model["radio_id"]},
        "bt": set(model["bluetooth"]),
        "mcu": {model["mcu"]["family"]} if model["mcu"] else set(),
        "effect": {"F7" if s["effect_version"] else "F3"} if s["effect_version"] is not None else set(),
        "gel": {str(s["color_chip_version"])} if s["color_chip_version"] is not None else set(),
    }


def applies(scope: str, model: dict) -> bool:
    if scope == "all":
        return True
    if scope == "app":
        return False
    attrs = attributes(model)
    for term in (t.strip() for t in scope.split(",")):
        key, _, values = term.partition(":")
        if key == "bt" and not values:
            if not model["bluetooth"]:
                return False
            continue
        if not attrs.get(key, set()) & set(values.split("|")):
            return False
    return True


# -- counts ------------------------------------------------------------------------

def counts(models: dict[str, dict], conclusions: dict[str, dict]) -> dict:
    """Every per-feature count the prose quotes, so none is typed by hand.

    README.md, docs/consolidated/models/model-support.md, polling.md and
    protocol.md carry them inside ``<!-- counts:NAME -->…<!-- /counts -->``
    fences that scripts/generate_model_support.py rewrites and
    tests/test_models_doc_generated.py checks.
    """
    caps = {k: v for k, v in json.loads(CAPS.read_text()).items() if isinstance(v, dict)}
    chips = json.loads(CHIPS.read_text())["versions"]
    coverage = json.loads(COVERAGE.read_text())
    catalogue = {(p.get("radioId") or "").upper(): p for p in json.loads(CATALOGUE.read_text())["products"]}
    mesh = {rid.upper() for image in coverage["bluetooth"] for rid in image["supportRadioIds"]}

    def n(pred) -> int:
        return sum(1 for c in caps.values() if pred(c))

    f3 = [c for c in caps.values() if c.get("effects") and not c.get("effect_version")]
    ranges: dict[str, int] = {}
    for c in caps.values():
        if c["min_kelvin"] != c["max_kelvin"]:
            key = f"{c['min_kelvin']}-{c['max_kelvin']}"
            ranges[key] = ranges.get(key, 0) + 1
    return {
        "lights": len(caps),
        "mesh_firmware_images": len(coverage["bluetooth"]),
        "mesh_products": len(mesh),
        "mesh_accessories": len(mesh) - len(caps),
        "catalogue_products": len(catalogue),
        "not_mesh": len(set(catalogue) - mesh),
        "not_mesh_with_bt_firmware": sum(1 for r, p in catalogue.items() if r not in mesh and p.get("hasBtFirmware")),
        "effects": n(lambda c: bool(c.get("effects"))),
        "effects_f7": n(lambda c: bool(c.get("effects")) and bool(c.get("effect_version"))),
        "effects_f3": len(f3),
        "effects_f3_three_gear": sum(1 for c in f3 if any(e["gears"] >= 3 for e in c["effects"])),
        "cct_range": n(lambda c: c["min_kelvin"] != c["max_kelvin"]),
        "no_cct_range": n(lambda c: c["min_kelvin"] == c["max_kelvin"]),
        "fixed_5600": n(lambda c: c["min_kelvin"] == c["max_kelvin"] == 5600),
        "lists_cct_mode": n(lambda c: "cct" in (c.get("modes") or [])),
        "battery": n(lambda c: bool(c.get("battery"))),
        "hsi": n(lambda c: "hsi" in (c.get("modes") or [])),
        "rgb": n(lambda c: "rgb" in (c.get("modes") or [])),
        "xy": n(lambda c: "xy" in (c.get("modes") or [])),
        "gels": n(lambda c: "color_chip" in (c.get("modes") or [])),
        "tint": n(lambda c: c.get("gm_min") != c.get("gm_max")),
        "tint_100": n(lambda c: c.get("gm_min") != c.get("gm_max") and c.get("gm_max") == 100),
        "tint_50": n(lambda c: c.get("gm_min") != c.get("gm_max") and c.get("gm_max") == 50),
        "fan": n(lambda c: bool(c.get("fan_modes"))),
        "control_modes": n(lambda c: bool(c.get("control_modes"))),
        "smoothness": n(lambda c: bool(c.get("smoothness_modes"))),
        "attachment": n(lambda c: bool(c.get("attachment"))),
        "selfie": n(lambda c: (c.get("selfie_max_kelvin") or 0) > 0),
        "tenths": n(lambda c: c.get("brightness_steps") == 1000),
        "mode_8": n(lambda c: "mode_8" in (c.get("modes") or [])),
        "electronic_control": n(lambda c: "electronic_control" in (c.get("modes") or [])),
        "pixel": n(lambda c: any(m.startswith("pixel_") for m in c.get("modes") or [])),
        "dimming_curve_catalogue": sum(1 for p in catalogue.values() if p.get("dimmingCurveMode") == 1),
        "dimming_curve_lights": n(lambda c: bool(c.get("dimming_curve"))),
        "gels_v1_r_gel": sum(1 for c in chips.get("1", []) if c["brand"] == 0),
        "gels_v1_l_gel": sum(1 for c in chips.get("1", []) if c["brand"] == 1),
        "verified": sum(1 for m in models.values() if m["verified"]),
        "conclusions": len(conclusions),
        "cct_ranges": dict(sorted(ranges.items(), key=lambda kv: (-kv[1], kv[0]))),
    }


# -- conclusions and live results --------------------------------------------------------

def load_conclusions() -> dict[str, dict]:
    text = PROTOCOL.read_text()
    heads = list(CONCLUSION.finditer(text))
    found = {}
    for i, head in enumerate(heads):
        end = heads[i + 1].start() if i + 1 < len(heads) else len(text)
        body = text[head.end():end]
        body = body.split("\n### ", 1)[0].split("\n## ", 1)[0]
        scope = APPLIES.search(body)
        frames = FRAMES.search(body)
        found[head.group(1)] = {
            "title": head.group(2).strip(),
            "applies_to": scope.group(1) if scope else "",
            # The spec frames (protocol_spec.json ids) the conclusion constrains;
            # None when the line is missing, [] for "none".
            "frames": None if not frames else sorted(re.findall(r"`([a-z]+:[a-z0-9-]+)`", frames.group(1))),
            "evidence": sorted(set(EVIDENCE.findall(body))),
        }
    return found


def load_live() -> dict[str, dict[str, dict[str, str]]]:
    """radioId -> conclusion -> {result, record}."""
    out: dict[str, dict[str, dict[str, str]]] = {}
    for path in sorted(LIVE.glob("*.md")):
        text = path.read_text()
        head = RECORD_HEAD.search(text)
        if not head:
            continue
        rows = out.setdefault(head.group(1), {})
        for cid, result in RESULT_ROW.findall(text):
            rows[cid] = {"result": result, "record": f"docs/live/{path.name}"}
    return out


def family_of(model: dict) -> str | None:
    return model["mcu"]["family"] if model["mcu"] else None


def basis(cid: str, conclusion: dict, rid: str, models: dict, live: dict) -> str:
    """Where a conclusion's standing on one model comes from, strongest first."""
    if cid in live.get(rid, {}):
        return "live"
    fam = family_of(models[rid])
    if fam and any(cid in rows for other, rows in live.items()
                   if other != rid and other in models and family_of(models[other]) == fam):
        return "sibling"
    if conclusion["evidence"] and set(conclusion["evidence"]) - {"live"}:
        return "static"
    return "assumed"


def build() -> dict:
    models = load_models()
    conclusions = load_conclusions()
    live = load_live()
    for cid, c in conclusions.items():
        c["live"] = {rid: rows[cid] for rid, rows in sorted(live.items()) if cid in rows}
        c["models"] = sorted(rid for rid, m in models.items() if applies(c["applies_to"], m))
    for rid, m in models.items():
        m["conclusions"] = {
            cid: basis(cid, c, rid, models, live)
            for cid, c in sorted(conclusions.items()) if rid in c["models"]
        }
    return {
        "_generated_by": "scripts/build_ir.py -- do not hand-edit",
        "_note": "Every model's chips, protocol selectors, command kinds and overrides, and every consolidated conclusion with the models it applies to and its live results. Basis per model: live (tested on it), sibling (tested on a model with the same MCU family), static (firmware or app evidence), assumed.",
        "models": models,
        "conclusions": conclusions,
        "counts": counts(models, conclusions),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    parser.add_argument("--output", type=Path, default=OUT)
    args = parser.parse_args(argv)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(build(), indent=1, ensure_ascii=False) + "\n")
    print(f"wrote {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
