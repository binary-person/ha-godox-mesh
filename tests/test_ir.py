"""ir/models.json, and the sources it joins, must agree.

The IR is where the capability table, firmware coverage, MCU families, model
notes, the consolidated conclusions and the live records' Results tables are
joined (``scripts/build_ir.py``); everything per-model downstream reads it.
These checks keep it current and keep its sources consistent with each other.
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("build_ir", REPO / "scripts" / "build_ir.py")
assert _spec and _spec.loader
build_ir = importlib.util.module_from_spec(_spec)
sys.modules["build_ir"] = build_ir
_spec.loader.exec_module(build_ir)

#: A result either held on the light or did not; a partial result means the
#: conclusion is broader than what was tested, and must be narrowed or split.
RESULTS = {"confirmed", "contradicted"}


def test_ir_matches_a_rebuild(tmp_path: Path) -> None:
    out = tmp_path / "models.json"
    build_ir.main(["--output", str(out)])
    assert out.read_text() == build_ir.OUT.read_text(), (
        "ir/models.json is stale: run `uv run python scripts/build_ir.py`"
    )


def test_every_applies_to_uses_the_vocabulary() -> None:
    families = set(json.loads(build_ir.FAMILIES.read_text())["families"])
    bad = []
    for cid, c in build_ir.load_conclusions().items():
        scope = c["applies_to"]
        if not scope:
            bad.append(f"{cid}: no Applies to")
            continue
        if scope in ("all", "bt", "app"):
            continue
        for term in (t.strip() for t in scope.split(",")):
            key, _, values = term.partition(":")
            vals = set(values.split("|")) if values else set()
            if key not in build_ir.SCOPE_KEYS:
                bad.append(f"{cid}: unknown term {key!r}")
            elif key == "mcu" and not vals <= families:
                bad.append(f"{cid}: unknown MCU family in {values!r}")
            elif key == "bt" and not vals <= set(build_ir.bt_chips()):
                bad.append(f"{cid}: unknown Bluetooth chip in {values!r}")
            elif key == "effect" and not vals <= {"F3", "F7"}:
                bad.append(f"{cid}: unknown effect frame in {values!r}")
            elif key == "model" and not vals <= set(build_ir.load_models()):
                bad.append(f"{cid}: unknown radioId in {values!r}")
            elif key == "gel" and not vals <= {"0", "1", "2", "3"}:
                bad.append(f"{cid}: unknown gel version in {values!r}")
    assert not bad, "\n".join(bad)


def test_live_results_are_consistent_with_conclusions() -> None:
    conclusions = build_ir.load_conclusions()
    models = build_ir.load_models()
    problems = []
    for rid, rows in build_ir.load_live().items():
        if rid not in models:
            problems.append(f"live record for unknown radioId {rid}")
            continue
        for cid, row in rows.items():
            c = conclusions.get(cid)
            if c is None:
                problems.append(f"{row['record']}: result for {cid}, which no consolidated section holds")
                continue
            if row["result"] not in RESULTS:
                problems.append(f"{row['record']}: {cid} result {row['result']!r}")
            if row["result"] == "contradicted":
                problems.append(f"{row['record']}: {cid} was contradicted on {rid}: drop or narrow it")
            if c["applies_to"] != "app" and not build_ir.applies(c["applies_to"], models[rid]):
                problems.append(f"{row['record']}: {cid} tested on {rid}, outside its Applies to ({c['applies_to']})")
    assert not problems, "\n".join(problems)


def test_every_conclusion_has_evidence() -> None:
    """A conclusion with no marker to evidence and no live result rests on nothing."""
    tested = {cid for rows in build_ir.load_live().values() for cid in rows}
    bare = [cid for cid, c in build_ir.load_conclusions().items() if not c["evidence"] and cid not in tested]
    assert not bare, f"conclusions with no evidence: {bare}"


def test_mcu_families_cover_every_measured_image() -> None:
    families = json.loads(build_ir.FAMILIES.read_text())
    measured = {e["radioId"] for e in json.loads((REPO / "ir" / "firmware-measurements.json").read_text())["mcu"]}
    assert measured == set(families["images"])
    unknown = {img["family"] for img in families["images"].values()} - set(families["families"])
    assert not unknown, f"images assigned to undefined families: {unknown}"


def test_every_conclusion_heading_reaches_the_ir() -> None:
    """A conclusion whose ID prefix the builder does not know must not vanish."""
    import re

    text = (REPO / "docs" / "consolidated" / "protocol.md").read_text()
    headings = set(re.findall(r"^#### ([A-Z]{2}-\d{2}) ", text, re.MULTILINE))
    built = set(json.loads((REPO / "ir" / "models.json").read_text())["conclusions"])
    assert headings, "no conclusion headings found"
    assert headings <= built, sorted(headings - built)


def test_every_conclusion_names_the_frames_it_constrains() -> None:
    """**Frames:** is authored per conclusion and checked against the spec, so the
    trace can tell which code chains each conclusion governs."""
    spec = json.loads((REPO / "src" / "godox_mesh_bt" / "protocol_spec.json").read_text())
    known = ({f"command:{k}" for k in spec["commands"]}
             | {f"surface:{k}" for k in spec["surface"] if not k.startswith("_")}
             | {f"reply:{k}" for k in spec["replies"] if not k.startswith("_")})
    bad = []
    for cid, c in build_ir.load_conclusions().items():
        if c["frames"] is None:
            bad.append(f"{cid}: no **Frames:** line")
        else:
            bad += [f"{cid}: unknown frame {f}" for f in c["frames"] if f not in known]
    assert not bad, "\n".join(bad)


def test_not_in_ha_names_what_the_app_offers_and_ha_does_not() -> None:
    """Gel base and offsets and colour-block colours are listed where the catalogue
    gives the app them (apk/commands.md gels); the dimming curve never is, since
    Home Assistant offers it wherever the app does (ST-11), and nor are the
    colour-block effects themselves, which it offers with the app's initial
    parameters."""
    catalogue = {
        (p.get("radioId") or "").upper(): p
        for p in json.loads(build_ir.CATALOGUE.read_text())["products"]
    }
    caps = {
        k: v for k, v in json.loads(build_ir.CAPS.read_text()).items() if isinstance(v, dict)
    }
    models = build_ir.load_models()
    for rid, c in caps.items():
        listed = models[rid]["not_in_ha"]
        modes = c.get("modes") or []
        assert "dimming curve" not in listed, rid
        assert rid in catalogue, rid
        version = c.get("color_chip_version", 0) if "color_chip" in modes else None
        assert ("gel base" in listed) == (version is not None and version >= 1), rid
        assert ("gel offsets" in listed) == (version == 2), rid
    tp2r = next(rid for rid, c in caps.items() if c.get("name") == "TP2R")
    assert "colour-block colours" in models[tp2r]["not_in_ha"]
    assert "colour-block effects" not in models[tp2r]["not_in_ha"]
