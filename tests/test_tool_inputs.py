"""A tool's declared inputs are what it really reads, and every output is regenerated somewhere.

Each tool declares ``# produces:`` and its inputs as hashless ``derives-from``
lines (``derives-from-local`` for gitignored material); ir/repo.json republishes
them as the repository's dependency graph. Here each tool that runs from a
clean checkout is run for real, into a temporary directory, with an audit hook
recording every file it opens: anything under the repository that is neither a
declared input nor one of its outputs fails.
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("markers", REPO / "scripts" / "markers.py")
assert _spec and _spec.loader
markers = importlib.util.module_from_spec(_spec)
sys.modules.setdefault("markers", markers)
_spec.loader.exec_module(markers)

_opened: list[Path] | None = None


def _hook(event: str, args: tuple) -> None:
    if _opened is None or event != "open" or not args or not isinstance(args[0], (str, Path)):
        return
    # Reads made by scripts/markers.py (the marker scan build_trace declares as
    # one input) are that module's, not the tool's.
    frame = sys._getframe(1)
    while frame is not None:
        if frame.f_code.co_filename.endswith("scripts/markers.py"):
            return
        frame = frame.f_back
    _opened.append(Path(args[0]).resolve())


sys.addaudithook(_hook)


def _load(name: str):
    spec = importlib.util.spec_from_file_location(f"_tool_{name}", REPO / "scripts" / f"{name}.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _declared(tool: str) -> tuple[list[str], list[str]]:
    """(inputs, outputs) a tool declares."""
    inputs = [m.target for m in markers.scan(REPO) if m.path == tool and m.digest is None]
    return inputs, markers.produces(REPO / tool)


def _run(name: str, tmp_path: Path, monkeypatch) -> list[Path]:
    global _opened
    module = _load(name)
    if name in {"build_ir", "build_trace", "generate_protocol_tables"}:
        call = lambda: module.main(["--output", str(tmp_path / "out")])  # noqa: E731
    elif name == "generate_traceability":
        monkeypatch.setattr(module, "OUT", tmp_path)
        call = module.main
    elif name == "generate_model_support":
        monkeypatch.setattr(module, "OUT", tmp_path / "models.md")
        monkeypatch.setattr(module, "STANDING", tmp_path / "standing.md")
        call = module.main
    elif name == "generate_capabilities":
        monkeypatch.setattr(sys, "argv", ["generate_capabilities", "--output", str(tmp_path / "caps.json"),
                                          "--color-chip-output", str(tmp_path / "chips.json")])
        call = module.main
    elif name == "vendor_lib":
        monkeypatch.setattr(module, "VENDOR_DIR", tmp_path / "_lib")
        call = module.main
    else:  # pragma: no cover
        raise AssertionError(name)
    monkeypatch.chdir(REPO)
    _opened = []
    try:
        call()
        return list(_opened)
    finally:
        _opened = None


#: Tools that run from a clean checkout. refresh_catalogues, analyse_firmware and
#: fetch_firmware need vendor material or the network.
TOOLS = ["build_ir", "build_trace", "generate_capabilities", "generate_model_support",
         "generate_protocol_tables", "generate_traceability", "vendor_lib"]


@pytest.mark.parametrize("name", TOOLS)
def test_a_tool_reads_only_what_it_declares(name: str, tmp_path: Path, monkeypatch) -> None:
    tool = f"scripts/{name}.py"
    inputs, outputs = _declared(tool)
    module_rewrites = [str(p.relative_to(REPO)) for p in getattr(_load(name), "FENCED", [])]
    allowed = [REPO / p for p in [*inputs, *outputs, *module_rewrites, tool, "scripts/markers.py"]]
    opened = _run(name, tmp_path, monkeypatch)
    undeclared = sorted({
        str(p.relative_to(REPO)) for p in opened
        if p.is_relative_to(REPO) and not p.is_relative_to(tmp_path)
        and not any(part in {".venv", "__pycache__"} for part in p.parts)
        and not any(p == a or p.is_relative_to(a) for a in allowed)
    })
    assert not undeclared, f"{tool} reads files it does not declare as derives-from: {undeclared}"
    assert opened, f"{tool} opened nothing: the audit hook is not recording"


def test_every_tool_output_is_regenerated_by_a_test() -> None:
    """Each ``# produces:`` path is named in some test, or is explicitly local-only."""
    #: Outputs whose regeneration needs material a clean checkout lacks.
    LOCAL_ONLY = {
        "ir/firmware-measurements.json": "needs the firmware corpus (nocommit/firmware); "
                                         "tests/test_firmware_measurements.py checks its joins",
    }
    graph = json.loads((REPO / "ir" / "repo.json").read_text())
    tests = "\n".join(p.read_text() for d in ("tests", "tests_ha") for p in (REPO / d).glob("test_*.py"))
    missing = [out for t in graph["tools"] for out in t["produces"]
               if out not in LOCAL_ONLY and out not in tests and Path(out).name not in tests]
    assert not missing, f"outputs no test regenerates: {missing}"
