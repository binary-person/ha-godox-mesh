"""The capability generator's hand-kept tables and the keys it hands the integration.

The regeneration check itself is tests_ha/test_capabilities_generated.py; these
need no Home Assistant.
"""

from __future__ import annotations

import ast
import importlib.util
import json
import sys
from pathlib import Path

from godox_mesh_bt import protocol as P

REPO = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("generate_capabilities", REPO / "scripts" / "generate_capabilities.py")
assert _spec and _spec.loader
gen = importlib.util.module_from_spec(_spec)
sys.modules["generate_capabilities"] = gen
_spec.loader.exec_module(gen)

TABLE = {k: v for k, v in json.loads(
    (REPO / "custom_components" / "godox_mesh" / "ir" / "capabilities.json").read_text()).items()
    if isinstance(v, dict)}
NOTES = json.loads((REPO / "docs" / "consolidated" / "models" / "model-notes.json").read_text())


def _read_keys() -> set[str]:
    """Every ``entry.get("<k>")`` / ``entry["<k>"]`` literal in capabilities.py."""
    tree = ast.parse((REPO / "custom_components" / "godox_mesh" / "capabilities.py").read_text())
    keys = set()
    for n in ast.walk(tree):
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == "get" \
                and isinstance(n.func.value, ast.Name) and n.func.value.id == "entry" \
                and n.args and isinstance(n.args[0], ast.Constant):
            keys.add(n.args[0].value)
        elif isinstance(n, ast.Subscript) and isinstance(n.value, ast.Name) and n.value.id == "entry" \
                and isinstance(n.slice, ast.Constant) and isinstance(n.slice.value, str):
            keys.add(n.slice.value)
    return keys


def test_the_sub_brand_table_is_the_library_s() -> None:
    assert gen._CHIP_SUB_BRAND == P.COLOR_CHIP_SUB_BRAND


def test_every_key_the_integration_reads_is_in_the_table() -> None:
    emitted = {k for entry in TABLE.values() for k in entry}
    assert _read_keys() <= emitted, sorted(_read_keys() - emitted)


def test_every_model_notes_default_reaches_the_integration() -> None:
    """A default set in model-notes.json must be emitted and read, or models.md
    would say it is off while Home Assistant still defaults it on."""
    read = _read_keys()
    for rid, entry in NOTES.items():
        if rid.startswith("_") or not isinstance(entry, dict):
            continue
        for key in entry.get("defaults", {}):
            assert f"{key}_default" in TABLE[rid.upper()], f"{rid}: {key} is not emitted"
            assert f"{key}_default" in read, f"{rid}: {key}_default is not read by capabilities.py"


def test_the_table_says_which_models_the_app_offers_a_dimming_curve() -> None:
    """``dimming_curve`` is the catalogue's ``dimmingCurveMode`` 1: the models whose
    colour-temperature screen in the vendor app offers a curve choice (ST-11)."""
    catalogue = {
        (p.get("radioId") or "").upper(): p
        for p in json.loads((REPO / "ir" / "product-catalogue.json").read_text())["products"]
    }
    for rid, entry in TABLE.items():
        assert entry["dimming_curve"] is (catalogue[rid].get("dimmingCurveMode") == 1), rid


def test_the_table_says_what_a_command_while_off_does_by_family() -> None:
    """``while_off`` is the model's MCU family's (PW-05, PW-06); null where the
    family is unknown -- a model with no audited image or identified board."""
    families = json.loads((REPO / "docs" / "firmware" / "mcu-families.json").read_text())
    members = {
        rid.upper(): entry["family"]
        for section in ("images", "boards")
        for rid, entry in families[section].items()
    }
    for rid, entry in TABLE.items():
        family = members.get(rid)
        behaviour = families["families"][family]["while_off"] if family else None
        if behaviour is None:
            assert entry["while_off"] is None, rid
        else:
            assert set(entry["while_off"]["turns_on"]) == set(behaviour["turns_on"]), rid
            assert set(entry["while_off"]["lit_stays_off"]) == set(behaviour["lit_stays_off"]), rid
    # Spot checks against the audit (docs/firmware/mcu/README.md).
    assert "F8" in TABLE["002A"]["while_off"]["turns_on"]  # TP2R, C1
    assert "FC" in TABLE["00B6"]["while_off"]["turns_on"]  # SL200 RF, C4
    assert TABLE["00A8"]["while_off"]["turns_on"] == ["F0", "F7"]  # LP800Bi, C8
    assert TABLE["007D"]["while_off"] == {"turns_on": [], "lit_stays_off": []}  # LP400R, C2
    assert TABLE["001D"]["while_off"]["lit_stays_off"] == ["F0", "F3"]  # UL150Bi II, C3
    assert TABLE["003F"]["while_off"] is None  # SL200III Bi: SH79F6442P, not traced


def test_the_table_says_whether_a_model_boots_on_by_family_and_image() -> None:
    """``boots_on`` is whether a light comes back on after a power cut (ST-05):
    the family's, unless its image is an exception; null where the family is
    unknown or the answer depends on something the integration cannot see."""
    families = json.loads((REPO / "docs" / "firmware" / "mcu-families.json").read_text())
    for rid, entry in TABLE.items():
        member = families["images"].get(rid) or families["boards"].get(rid)
        if member is None:
            assert entry["boots_on"] is None, rid
            continue
        expected = member.get("boots_on", families["families"][member["family"]]["boots_on"])
        assert entry["boots_on"] is expected, rid
    # Spot checks against docs/firmware/mcu/README.md (power at boot).
    assert TABLE["002A"]["boots_on"] is True  # TP2R, C1
    assert TABLE["007D"]["boots_on"] is True  # LP400R, C2
    assert TABLE["00B6"]["boots_on"] is True  # SL200 RF, C4
    assert TABLE["00BD"]["boots_on"] is True  # OP200R, C5
    assert TABLE["00A8"]["boots_on"] is True  # LP800Bi, C8
    assert TABLE["00B3"]["boots_on"] is False  # RS100BI: off unless the key is held
    assert TABLE["00B4"]["boots_on"] is False  # RS100R
    assert TABLE["00A6"]["boots_on"] is False  # ML40Bi: waits for the power key
    assert TABLE["00A4"]["boots_on"] is None  # ML100Bi: its saved Quick Boot option
    assert TABLE["001D"]["boots_on"] is None  # UL150Bi II, C3: board inputs decide
    assert TABLE["00CF"]["boots_on"] is False  # LT1, C7: off until the power key
    assert TABLE["003F"]["boots_on"] is None  # SL200III Bi: SH79F6442P, not traced
