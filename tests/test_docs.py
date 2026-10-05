"""The documentation's cross-references must hold.

Every Markdown link and anchor must resolve; every conclusion ID cited anywhere
must name a section of docs/consolidated/protocol.md; code must not restate a
withdrawn claim; and every frame quoted in the docs must carry a valid CRC.
Derivation drift -- a hand-written spot falling behind what it was written
from -- is tests/test_markers.py's job.
"""

from __future__ import annotations

import re
import unicodedata
from functools import cache
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
DOCS = REPO / "docs"
PROTOCOL = DOCS / "consolidated" / "protocol.md"

#: Markdown files whose links are checked.
LINKED = [
    *sorted(DOCS.rglob("*.md")),
    REPO / "README.md",
    REPO / "tools" / "tc32" / "README.md",
    REPO / "tools" / "lk8620" / "README.md",
]

#: Where finding IDs may be cited from, besides the docs.
CITING_CODE = ["src", "custom_components", "tests", "tests_ha", "scripts"]

#: Conclusion prefixes, read from the conclusion headings themselves (ST, RB,
#: PW, FX, GL, VR, TR today), so a new group is checked without editing this file.
PREFIXES = tuple(sorted(set(re.findall(r"^####\s+([A-Z]{2})-\d{2}\b", PROTOCOL.read_text(), re.MULTILINE))))
FINDING_ID = rf"(?:{'|'.join(PREFIXES)})-\d{{2}}"
HEADING = re.compile(rf"^####\s+({FINDING_ID})\b(.*)$", re.MULTILINE)
CITATION = re.compile(rf"\b({FINDING_ID})\b")
LINK = re.compile(r"\[([^\]]*)\]\(([^)\s]+)\)")


def _slug(heading: str) -> str:
    """GitHub's anchor for a heading."""
    text = re.sub(r"[`*_]|\[([^\]]*)\]\([^)]*\)", r"\1", heading.strip().lower())
    text = "".join(
        ch for ch in text
        if ch in " -" or unicodedata.category(ch)[0] in "LN"
    )
    return text.replace(" ", "-")


@cache
def _anchors(path: Path) -> frozenset[str]:
    seen: dict[str, int] = {}
    out = set()
    in_code = False
    for line in path.read_text().splitlines():
        if line.startswith("```"):
            in_code = not in_code
        if in_code or not line.startswith("#"):
            continue
        base = _slug(line.lstrip("#"))
        n = seen.get(base, 0)
        seen[base] = n + 1
        out.add(base if n == 0 else f"{base}-{n}")
    return frozenset(out)


def _links(path: Path) -> list[tuple[str, str]]:
    text = re.sub(r"```.*?```", "", path.read_text(), flags=re.DOTALL)
    return [(m.group(1), m.group(2)) for m in LINK.finditer(text)]


def _findings() -> dict[str, dict]:
    """ID -> heading for every conclusion section."""
    text = re.sub(r"```.*?```", "", PROTOCOL.read_text(), flags=re.DOTALL)
    found: dict[str, dict] = {}
    for head in HEADING.finditer(text):
        assert head.group(1) not in found, f"{head.group(1)} defined twice"
        found[head.group(1)] = {"title": head.group(2).strip()}
    return found


@pytest.mark.parametrize("path", LINKED, ids=lambda p: str(p.relative_to(REPO)))
def test_links_and_anchors_resolve(path: Path) -> None:
    broken = []
    for text, target in _links(path):
        if re.match(r"[a-z]+:", target):
            continue
        file_part, _, anchor = target.partition("#")
        dest = (path.parent / file_part).resolve() if file_part else path
        if not dest.exists():
            broken.append(f"[{text}]({target}): no such file")
        elif anchor and dest.suffix == ".md" and anchor not in _anchors(dest):
            broken.append(f"[{text}]({target}): no heading '#{anchor}'")
    assert not broken, "\n".join(broken)


def _citations(paths: list[Path]) -> dict[str, list[str]]:
    cites: dict[str, list[str]] = {}
    for path in paths:
        for n, line in enumerate(path.read_text(errors="ignore").splitlines(), 1):
            for fid in CITATION.findall(line):
                cites.setdefault(fid, []).append(f"{path.relative_to(REPO)}:{n}")
    return cites


def _code_files() -> list[Path]:
    out = []
    for top in CITING_CODE:
        for path in (REPO / top).rglob("*.py"):
            if "_lib" in path.parts or "__pycache__" in path.parts:
                continue
            if path == Path(__file__).resolve():
                continue
            out.append(path)
    return out


def test_every_cited_finding_exists() -> None:
    findings = _findings()
    docs = [p for p in DOCS.rglob("*.md") if p != PROTOCOL]
    unknown = {
        fid: where for fid, where in _citations(docs + _code_files()).items()
        if fid not in findings
    }
    assert not unknown, "\n".join(f"{fid} cited at {', '.join(w)}" for fid, w in unknown.items())


def test_code_does_not_cite_superseded_documents() -> None:
    """docs/history/ is kept for the record; current code must not rest on it."""
    bad = [
        f"{path.relative_to(REPO)}:{n}"
        for path in _code_files()
        for n, line in enumerate(path.read_text(errors="ignore").splitlines(), 1)
        if "docs/history/" in line
    ]
    assert not bad, "cite docs/consolidated/protocol.md or a finding ID instead: " + ", ".join(bad)


#: Withdrawn claims, as they tend to be phrased in comments. A code comment can
#: restate a withdrawn claim without citing its ID, which the check above cannot
#: see; these patterns catch the phrasings that were found in this repository.
WITHDRAWN_PHRASES = {
    "TR-90": r"retransmit\w*[^.\n]{0,30}until[^.\n]{0,20}ack",
    "RB-92": r"padded[^.\n]{0,40}no reply",
    "FX-90": r"(never can|can never|cannot) be (read|polled)( back)?[^.\n]{0,20}(effect|speed)"
             r"|(effect|speed)[^.\n]{0,40}(never can|can never|cannot) be (read|polled)"
             r"|effect speed never can\b",
    "FX-91": r"harmless[^.\n]{0,40}clamp",
    "RB-94": r"effect symbol otherwise",
    "RB-93": r"commanded values read back (correctly|exactly)",
    "FX-92": r"(silently )?ignored by the firmware",
    "RB-90": r"status reply while (in colour|an effect)",
}


def test_prefixes_cover_every_group() -> None:
    assert {"ST", "RB", "PW", "FX", "GL", "VR", "TR"} <= set(PREFIXES)


def test_withdrawn_ids_are_not_reused() -> None:
    """A withdrawn claim keeps its own (retired) ID; no live conclusion may carry it."""
    assert not set(WITHDRAWN_PHRASES) & set(_findings())


def test_code_does_not_restate_a_withdrawn_claim() -> None:
    bad = []
    for path in _code_files():
        text = path.read_text(errors="ignore")
        for fid, pattern in WITHDRAWN_PHRASES.items():
            for m in re.finditer(pattern, text, re.IGNORECASE):
                line = text.count("\n", 0, m.start()) + 1
                bad.append(f"{path.relative_to(REPO)}:{line} restates {fid}: {m.group(0)!r}")
    assert not bad, "\n".join(bad)


#: An 8-byte V2 frame quoted in the docs: sub-command, six bytes, CRC.
FRAME = re.compile(r"`((?:[0-9a-f]{2} ){7}[0-9a-f]{2})`|`([0-9a-f]{16})`")
#: Sub-command bytes whose frames carry a CRC in byte 7.
V2_SUBS = {0xA0, 0xA1, 0xA2, 0xA3, 0xA4, 0xA5, 0xA6, 0xAF, 0xE0,
           0xF0, 0xF1, 0xF2, 0xF3, 0xF4, 0xF5, 0xFD, 0xFE}


def test_quoted_frames_have_valid_checksums() -> None:
    """A mistyped frame in a document is a wrong fact that looks exactly right."""
    from godox_mesh_bt.crypto import checksum

    bad = []
    for path in [*DOCS.rglob("*.md"), REPO / "README.md"]:
        for m in FRAME.finditer(path.read_text()):
            frame = bytes.fromhex((m.group(1) or m.group(2)).replace(" ", ""))
            if frame[0] not in V2_SUBS:
                continue
            if checksum(frame[:7]) != frame[7]:
                bad.append(f"{path.relative_to(REPO)}: {frame.hex(' ')} (CRC should be {checksum(frame[:7]):02x})")
    assert not bad, "\n".join(bad)


#: A repository path written out in code, a docstring, a generated note or a
#: document (not a relative Markdown link, which test_links_and_anchors_resolve
#: checks): `docs/…`, `ir/…`, `scripts/…` and so on.
REPO_PATH = re.compile(
    r"(?<![\w/.-])((?:docs|ir|scripts|src|tools|custom_components|tests|tests_ha)/[\w./-]*\w\.(?:md|json|py))")

#: Paths that are gitignored on purpose -- fetched, not vendored -- so a clean
#: checkout lacks them though the docs that explain how to fetch them name
#: them. Each must be listed verbatim in .gitignore.
LOCAL_ONLY: frozenset[str] = frozenset({"tools/tc32/generate_sleigh.py"})

#: Stale references already reported to their owner, still to fix. Each must
#: still be stale (so a fix removes it here too); nothing else may be.
STALE_PENDING: set[tuple[str, str]] = set()


def _stale_paths() -> set[tuple[str, str]]:
    found = set()
    for top in ("docs", "src", "custom_components", "scripts", "tests", "tests_ha", "tools", "README.md", "agents.md"):
        root = REPO / top
        files = [root] if root.is_file() else [
            p for p in root.rglob("*") if p.is_file() and p.suffix in (".md", ".py", ".json")]
        for path in files:
            rel = path.relative_to(REPO)
            if {"_lib", "__pycache__", "history", "nocommit"} & set(rel.parts) or path == Path(__file__).resolve():
                continue
            for target in REPO_PATH.findall(path.read_text(errors="ignore")):
                if target in LOCAL_ONLY:
                    continue
                if not (REPO / target).exists() and not (path.parent / target).exists():
                    found.add((str(rel), target))
    return found


def test_repo_paths_named_in_code_and_docs_exist() -> None:
    stale = _stale_paths()
    assert not stale - STALE_PENDING, "paths that do not exist:\n" + "\n".join(
        f"{f}: {t}" for f, t in sorted(stale - STALE_PENDING))
    assert not STALE_PENDING - stale, f"fixed -- drop from STALE_PENDING: {sorted(STALE_PENDING - stale)}"


def test_local_only_paths_are_gitignored() -> None:
    """A path may be named while absent only because it is never committed."""
    ignored = {line.strip() for line in (REPO / ".gitignore").read_text().splitlines()}
    assert LOCAL_ONLY <= ignored, sorted(LOCAL_ONLY - ignored)
