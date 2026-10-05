"""Derivation markers: an upstream change must be loud downstream.

A downstream spot -- a file, a Markdown section, a line of code -- that was
written from something upstream says so with a marker carrying a hash of that
upstream as it was when the downstream was last brought in line::

    <!-- derives-from: docs/firmware/bt-chip.md#41-fd-01-record-read-0x2fbe @3f9a1c02d4 -->
    # derives-from: RB-04 @77b2e01aa9

When the upstream changes, its hash no longer matches and this test names every
spot that depends on it. Review each, update it if needed, then re-stamp:
``uv run python scripts/markers.py restamp <file>``. A tool that produces a file
declares ``# produces: <path>`` and its inputs as hashless ``derives-from``
lines; a regeneration test guards those instead.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("markers", REPO / "scripts" / "markers.py")
assert _spec and _spec.loader
markers = importlib.util.module_from_spec(_spec)
sys.modules["markers"] = markers
_spec.loader.exec_module(markers)


def test_markers_exist() -> None:
    assert len(markers.scan(REPO)) > 20


def test_every_marker_resolves_and_is_current() -> None:
    problems = [p for p in markers.check(REPO)]
    assert not problems, (
        "derivation drift -- review each spot, then "
        "`uv run python scripts/markers.py restamp <file>`:\n" + "\n".join(problems)
    )


def test_hashless_markers_only_on_tools() -> None:
    """An unhashed edge is only allowed where a regeneration test guards it."""
    bad = [
        f"{m.where}: {m.target}"
        for m in markers.scan(REPO)
        if m.digest is None and not markers.produces(REPO / m.path)
    ]
    assert not bad, "a derives-from without @hash must be in a file that declares # produces:\n" + "\n".join(bad)


def test_hash_ignores_markers_and_formatting() -> None:
    a = markers.digest("Some **text**  here\n<!-- derives-from: x @ab12 -->\n")
    b = markers.digest("Some text here\n")
    assert a == b


def test_repo_graph_is_current(tmp_path: Path) -> None:
    out = tmp_path / "repo.json"
    markers.main(["graph", "--output", str(out)])
    assert out.read_text() == (REPO / "ir" / "repo.json").read_text(), (
        "ir/repo.json is stale: run `uv run python scripts/markers.py graph`"
    )


def test_restamp_json_accepts_a_relative_path(tmp_path: Path, monkeypatch) -> None:
    (tmp_path / "up.md").write_text("upstream text\n")
    (tmp_path / "down.json").write_text('{"derives_from": [{"target": "up.md", "hash": "0000000000"}]}\n')
    monkeypatch.chdir(tmp_path)
    assert markers.restamp(tmp_path, [Path("down.json")]) == 1
    assert markers.check(tmp_path) == []


def test_the_frames_line_is_not_part_of_a_conclusion_s_hash() -> None:
    """**Frames:** says which code a conclusion governs, and the trace checks it;
    changing it must not flag every spot derived from the claim."""
    claim = "#### XX-01 A claim\n\n- **Applies to:** `all`\n- The claim itself.\n"
    with_frames = claim.replace("`all`\n", "`all`\n- **Frames:** `command:cct`\n")
    assert markers.digest(claim) == markers.digest(with_frames)


# -- local-only inputs (a clean checkout, as CI has, has no nocommit/) -----------------


def test_a_local_input_is_recorded_but_not_resolved(tmp_path: Path) -> None:
    """``derives-from-local`` names gitignored material: a checkout without it passes."""
    (tmp_path / "scripts").mkdir()
    (tmp_path / "scripts" / "tool.py").write_text(
        "# produces: out.json\n# derives-from-local: nocommit/api\n"
    )
    assert not (tmp_path / "nocommit").exists()
    assert markers.check(tmp_path) == []
    tool = markers.graph(tmp_path)["tools"][0]
    assert tool["local_inputs"] == ["nocommit/api"] and tool["inputs"] == []
    # The same input declared as an ordinary marker fails on that checkout.
    (tmp_path / "scripts" / "tool.py").write_text("# produces: out.json\n# derives-from: nocommit/api\n")
    assert markers.check(tmp_path) != []


def test_no_ordinary_marker_targets_a_gitignored_path() -> None:
    """What a clean checkout cannot resolve must be a ``derives-from-local``."""
    import subprocess

    targets = sorted({m.target.split("::")[0].split("#")[0] for m in markers.scan(REPO)
                      if not m.local and not markers.FINDING.match(m.target)})
    assert not [t for t in targets if t.startswith("nocommit")]
    try:
        ignored = subprocess.run(["git", "check-ignore", "--no-index", "--stdin"], cwd=REPO,
                                 input="\n".join(targets), capture_output=True, text=True).stdout.split()
    except OSError:
        return
    assert not ignored, f"markers name gitignored paths (use derives-from-local): {ignored}"


def test_local_markers_only_on_tools() -> None:
    bad = [m.where for m in markers.scan(REPO) if m.local and not markers.produces(REPO / m.path)]
    assert not bad


# -- the digest of Python targets ------------------------------------------------------


def test_python_hash_sees_indentation() -> None:
    a = "def f(a):\n    if a:\n        x()\n        y()\n"
    b = "def f(a):\n    if a:\n        x()\n    y()\n"
    assert markers.py_digest(a, "f") != markers.py_digest(b, "f")


def test_python_hash_sees_power_versus_multiply() -> None:
    assert markers.py_digest("def f(a, b):\n    return a ** b\n", "f") != \
        markers.py_digest("def f(a, b):\n    return a * b\n", "f")
    assert markers.py_digest("def f(*args):\n    pass\n", "f") != markers.py_digest("def f(args):\n    pass\n", "f")


def test_python_hash_sees_decorators() -> None:
    plain = "class A:\n    def m(self):\n        return 1\n"
    decorated = "class A:\n    @callback\n    def m(self):\n        return 1\n"
    assert markers.py_digest(plain, "A.m") != markers.py_digest(decorated, "A.m")


def test_python_hash_ignores_comments_and_formatting_but_not_docstrings() -> None:
    a = 'def f(a):\n    """Doc."""\n    return g(a, 1)\n'
    b = 'def f(a):  # why\n    """Doc."""\n    # derives-from: RB-04 @0123456789\n    return g(\n        a,\n        1,\n    )\n'
    c = 'def f(a):\n    """Other doc."""\n    return g(a, 1)\n'
    assert markers.py_digest(a, "f") == markers.py_digest(b, "f")
    assert markers.py_digest(a, "f") != markers.py_digest(c, "f")


def test_python_hash_covers_a_property_setter() -> None:
    getter = "class A:\n    @property\n    def v(self):\n        return self._v\n"
    both = getter + "    @v.setter\n    def v(self, x):\n        self._v = x\n"
    changed = getter + "    @v.setter\n    def v(self, x):\n        self._v = -x\n"
    assert markers.py_digest(both, "A.v") != markers.py_digest(changed, "A.v")


def test_whole_python_files_are_hashed_by_syntax(tmp_path: Path) -> None:
    (tmp_path / "m.py").write_text("x = 1\n")
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "d.md").write_text("<!-- derives-from: m.py @" + markers.stamp(tmp_path, "m.py") + " -->\n")
    (tmp_path / "m.py").write_text("# a comment\nx = 1  # same\n")
    assert markers.check(tmp_path) == []
    (tmp_path / "m.py").write_text("x = 2\n")
    assert markers.check(tmp_path) != []


# -- placement ----------------------------------------------------------------------------


def test_no_marker_block_is_duplicated() -> None:
    """The same target twice within five lines of one file is a copy-paste slip."""
    by_file: dict[str, list] = {}
    for m in markers.scan(REPO):
        if m.line:
            by_file.setdefault(m.path, []).append(m)
    dupes = [f"{a.where} = {b.where}: {a.target}"
             for ms in by_file.values() for i, a in enumerate(ms) for b in ms[i + 1:]
             if a.target == b.target and 0 < b.line - a.line <= 5]
    assert not dupes, "\n".join(dupes)


def test_scanning_is_relative_to_the_repository(tmp_path: Path) -> None:
    """A checkout under a directory named ``ir`` (or ``nocommit``) still scans."""
    root = tmp_path / "ir" / "repo"
    (root / "docs").mkdir(parents=True)
    (root / "docs" / "a.md").write_text("x\n")
    (root / "docs" / "b.md").write_text("<!-- derives-from: " + "docs" + "/a.md @0000000000 -->\n")
    assert len(markers.scan(root)) == 1


def test_scanned_names_exist_with_their_exact_case() -> None:
    names = {p.name for p in REPO.iterdir()}
    assert [top for top in markers.SCANNED if top not in names] == []


def test_a_conclusion_id_must_head_exactly_one_section(tmp_path: Path) -> None:
    doc = tmp_path / "docs" / "consolidated"
    doc.mkdir(parents=True)
    (doc / "a.md").write_text("#### XX-01 One\n\ntext\n")
    (tmp_path / "docs" / "b.md").write_text("<!-- derives-from: XX-01 @0000000000 -->\n")
    assert "changed" in markers.check(tmp_path)[0]
    (doc / "b.md").write_text("#### XX-01 Again\n\nother\n")
    assert "more than one section" in markers.check(tmp_path)[0]
