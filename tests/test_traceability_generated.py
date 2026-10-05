"""ir/trace.json and docs/traceability/ must match a fresh build."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, REPO / "scripts" / f"{name}.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


build = _load("build_trace")
gen = _load("generate_traceability")
IR = json.loads((REPO / "ir" / "trace.json").read_text())


def test_trace_ir_is_current() -> None:
    assert json.loads(json.dumps(build.build())) == IR, (
        "ir/trace.json is stale: run `uv run python scripts/build_trace.py`"
    )


def test_pages_are_current() -> None:
    pages = gen.render()
    assert set(pages) == {"README.md", "protocol.md", "conclusions.md", "capabilities.md", "settings.md", "gaps.md"}
    for name, text in pages.items():
        assert (gen.OUT / name).read_text() == text, (
            f"docs/traceability/{name} is stale: run `uv run python scripts/generate_traceability.py`"
        )


def test_every_conclusion_and_frame_has_a_row() -> None:
    conclusions = json.loads((REPO / "ir" / "models.json").read_text())["conclusions"]
    assert {c["id"] for c in IR["conclusions"]} == set(conclusions)
    spec = json.loads((REPO / "src" / "godox_mesh_bt" / "protocol_spec.json").read_text())
    want = ({f"command:{k}" for k in spec["commands"]}
            | {f"surface:{k}" for k in spec["surface"] if not k.startswith("_")}
            | {f"reply:{k}" for k in spec["replies"] if not k.startswith("_")})
    assert {r["id"] for r in IR["protocol"]} == want


def test_chains_follow_the_call_graph() -> None:
    rows = {r["id"]: r for r in IR["protocol"]}
    assert rows["command:cct"]["link"] == ["GodoxMeshLink.async_set_light"]
    assert "sensor.py::GodoxBatterySensor.async_update" in rows["reply:battery"]["entities"]
    assert "select.py::GodoxColorChipSelect.async_select_option" in rows["command:gel"]["entities"]


def test_markers_resolve_to_the_symbol_below_them() -> None:
    st08 = next(c for c in IR["conclusions"] if c["id"] == "ST-08")
    assert any(x["symbol"] == "GodoxLight._on_status" for x in st08["code"])


# -- dispatcher signals (M-28): entities that act through the light are on its chains --


def test_numbers_and_selects_that_act_through_the_light_are_on_its_chains() -> None:
    rows = {r["id"]: r for r in IR["protocol"]}
    assert "number.py::GodoxTintNumber.async_set_native_value" in rows["command:cct"]["entities"]
    assert "number.py::GodoxEffectSpeedNumber.async_set_native_value" in rows["command:effect"]["entities"]
    assert "number.py::GodoxChromaticityNumber.async_set_native_value" in rows["command:xy"]["entities"]
    assert "select.py::GodoxCctRangeSelect.async_select_option" in rows["command:cct"]["entities"]


def test_every_signal_sent_has_a_receiver() -> None:
    dispatch = build.call_graph()["dispatch"]
    assert dispatch, "no dispatcher signals found: the AST pattern no longer matches"
    lonely = [sig for sig, d in dispatch.items() if d["senders"] and not d["receivers"]]
    assert not lonely, f"signals sent that nothing connects: {lonely}"


# -- marker attribution (M-19) ----------------------------------------------------------


#: Library and integration markers that are deliberately module-level: they back
#: the module docstring, not one definition, so they can cover no frame.
MODULE_LEVEL_OK = {
    ("custom_components/godox_mesh/number.py", "FX-04"),
    ("custom_components/godox_mesh/number.py", "FX-05"),
    ("custom_components/godox_mesh/number.py", "ST-08"),
}


def test_every_code_marker_belongs_to_a_definition() -> None:
    loose = [f"{m['path']}:{m['line']} {m['target']}" for m in build.code_markers()
             if m["layer"] in {"library", "integration"} and not m["symbol"]
             and (m["path"], m["target"]) not in MODULE_LEVEL_OK]
    assert not loose, "markers attached to no definition (module level):\n" + "\n".join(loose)


def test_a_long_marker_block_attaches_to_the_definition_below(tmp_path, monkeypatch) -> None:
    src = tmp_path / "m.py"
    src.write_text("\n".join(["x = 1", "", *[f"# derives-from: RB-0{i}" for i in range(1, 10)],
                              "# a comment", "", "def f():", "    # derives-from: RB-10", "    return 1", ""]))
    monkeypatch.setattr(build, "REPO", tmp_path)
    build._definitions.cache_clear()
    build._spans.cache_clear()
    try:
        assert build._symbol("m.py", 3) == "f"
        assert build._symbol("m.py", 16) == "f"   # inside the body
    finally:
        build._definitions.cache_clear()
        build._spans.cache_clear()


# -- coverage (M-29, M-30) ---------------------------------------------------------------


def _graph(down=None, entity_of=None, link_of=None, controller_of=None) -> dict:
    return {"down": down or {}, "entity_of": entity_of or {}, "link_of": link_of or {},
            "controller_of": controller_of or {}, "direct_of": {}, "helpers_of": {},
            "controller_helpers": {}}


def test_a_mark_on_a_caller_does_not_cover_another_path() -> None:
    """Two entry points reach the same sender; marking one leaves the other open."""
    graph = _graph(
        down={"light.py::L.turn_on": ["light.py::L.send"], "light.py::L.tint": ["light.py::L.send"]},
        entity_of={"GodoxMeshLink.set": ["light.py::L.send"]},
        link_of={"GodoxController.set": ["GodoxMeshLink.set"]},
        controller_of={"build": ["GodoxController.set"]})
    row = {"functions": ["build"], "controller": ["GodoxController.set"], "link": ["GodoxMeshLink.set"],
           "entities": ["light.py::L.send", "light.py::L.tint", "light.py::L.turn_on"]}
    on_caller = build.coverage(row, graph, {"custom_components/godox_mesh/light.py::L.turn_on"})
    assert on_caller["uncovered"] == ["light.py::L.tint"]
    on_sender = build.coverage(row, graph, {"custom_components/godox_mesh/light.py::L.send"})
    assert on_sender["uncovered"] == [] and on_sender["integration"] and not on_sender["library"]
    on_builder = build.coverage(row, graph, {"src/godox_mesh_bt/protocol.py::build"})
    assert on_builder["uncovered"] == [] and on_builder["library"]


def test_a_bare_method_name_does_not_match() -> None:
    graph = _graph(entity_of={"GodoxMeshLink.set": ["light.py::L.send"]})
    row = {"functions": ["build"], "controller": [], "link": ["GodoxMeshLink.set"],
           "entities": ["light.py::L.send"]}
    assert build.coverage(row, graph, {"custom_components/godox_mesh/select.py::S.send"})["uncovered"]


def test_tests_and_research_do_not_honour_a_conclusion() -> None:
    concl = {c["id"]: c for c in IR["conclusions"]}
    for cid in IR["gaps"]["conclusions_marked_only_in_tests_or_research"]:
        assert all(x["layer"] in {"tests", "research"} for x in concl[cid]["code"])
    assert all(x["layer"] != "library" or "/research/" not in x["path"]
               for c in IR["conclusions"] for x in c["code"])


# -- settings (M-31) ----------------------------------------------------------------------


def test_an_option_maps_to_the_attribute_whose_key_it_is() -> None:
    rows = {s["option"]: s for s in IR["settings"]}
    assert rows["CONF_MESH"]["node_attribute"] is None       # entry.data[CONF_MESH]["node_address"]
    assert rows["CONF_NODE_ADDRESS"]["node_attribute"] == "address"
    assert rows["CONF_READBACK"]["node_attribute"] == "readback"
    assert rows["CONF_READBACK"]["default"] == ["False"]
    assert rows["CONF_MESH_STATE_JSON"]["used_in"], "read directly by the setup flow"


# -- the gaps are reviewed (M-27) -----------------------------------------------------------

ALLOWLIST = REPO / "tests" / "traceability_allowlist.json"


def test_gaps_are_reviewed() -> None:
    """Every gap is accepted with a reason, or listed as open work.

    A new gap -- including one made by editing a conclusion's **Frames:** line --
    or one that silently vanished fails here until someone updates
    tests/traceability_allowlist.json.
    """
    allow = json.loads(ALLOWLIST.read_text())
    reviewed = {k: sorted(v) for k, v in allow.items() if not k.startswith("_")}
    now = IR["gaps"]
    new = {k: sorted(set(v) - set(reviewed.get(k, {}))) for k, v in now.items()}
    gone = {k: sorted(set(v) - set(now.get(k, []))) for k, v in reviewed.items()}
    new = {k: v for k, v in new.items() if v}
    gone = {k: v for k, v in gone.items() if v}
    assert not new and not gone, (
        f"gaps changed -- review each and update {ALLOWLIST.relative_to(REPO)}:\n"
        f"new: {json.dumps(new, indent=1)}\nno longer a gap: {json.dumps(gone, indent=1)}")


def test_every_reviewed_gap_has_a_reason() -> None:
    allow = json.loads(ALLOWLIST.read_text())
    bare = [f"{k}: {item}" for k, v in allow.items() if not k.startswith("_")
            for item, reason in v.items() if not str(reason).strip()]
    assert not bare
