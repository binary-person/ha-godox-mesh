"""Derivation markers: find them, check them, re-stamp them, graph them.

A marker says that the spot it sits in was derived from an upstream target, and
records a hash of that target as it was then::

    <!-- derives-from: <target> @<hash> -->      Markdown
    # derives-from: <target> @<hash>            code

Targets:

* ``RB-04`` -- a consolidated section, found by the ID its heading starts with
* ``path/to/file`` -- a whole file
* ``path/to/doc.md#anchor`` -- a Markdown section: its heading, to the next
  heading of the same or a higher level (GitHub's anchor for the heading)
* ``path/to/module.py::Name`` or ``::Class.method`` -- a Python definition

A tool that writes a file declares ``# produces: <path>``; its inputs are
``derives-from`` lines without a hash, because a regeneration test guards them.
An input that exists only on the machine that ran the tool (vendor material under
``nocommit/``, which is gitignored) is declared ``# derives-from-local: <path>``:
the graph records it, but ``check`` does not resolve it, so a clean checkout
(CI) passes and still says what it could not check.

Hashes: Markdown and other text are hashed with markers, **Frames:** lines and
emphasis dropped and whitespace collapsed. Python targets (``file.py::Name`` and
whole ``.py`` files) are hashed from their syntax tree -- decorators and
docstrings included, comments and formatting not -- so a changed indentation,
operator or decorator flags, and a re-wrapped line does not.

JSON has no comments, so a hand-curated JSON object says the same thing with a
``"derives_from": [{"target": ..., "hash": ...}]`` list.

Commands::

    uv run python scripts/markers.py check              # list stale or broken markers
    uv run python scripts/markers.py restamp FILE...    # show each changed upstream, re-stamp it
    uv run python scripts/markers.py graph              # write ir/repo.json
"""

from __future__ import annotations

import argparse
import ast
import hashlib
import json
import re
import sys
import unicodedata
from dataclasses import dataclass
from pathlib import Path

# produces: ir/repo.json

REPO = Path(__file__).resolve().parents[1]
SCANNED = ("docs", "src", "custom_components", "scripts", "tests", "tests_ha", "tools",
           "README.md", "agents.md")
#: Path parts (relative to the repository) never scanned: generated IR, the
#: vendored library copy, local-only material.
SKIP_PARTS = {"_lib", "__pycache__", ".venv", "nocommit", "_findings_staging", "ir"}
#: Files that show the marker syntax in their documentation rather than use it.
EXAMPLES = {"scripts/markers.py", "tests/test_markers.py"}
CONSOLIDATED = "docs/consolidated"

MARKER = re.compile(
    r"^\s*(?:<!--|#)\s*derives-from:\s*(?P<target>\S+)(?:\s+@(?P<digest>[0-9a-f]+))?\s*(?:-->)?\s*$"
)
LOCAL = re.compile(r"^\s*#\s*derives-from-local:\s*(?P<target>\S+)\s*$")
PRODUCES = re.compile(r"^\s*#\s*produces:\s*(?P<path>\S+)\s*$", re.MULTILINE)
FINDING = re.compile(r"^[A-Z]{2}-\d{2}$")
HEADING = re.compile(r"^(#{1,6})\s+(.*)$")


@dataclass(frozen=True)
class Marker:
    path: str          # file the marker is in, relative to the repo
    line: int
    target: str
    digest: str | None
    local: bool = False   # derives-from-local: recorded, never resolved

    @property
    def where(self) -> str:
        return f"{self.path}:{self.line}"


# -- hashing ---------------------------------------------------------------------

#: A conclusion's **Frames:** line names the code it governs; the trace checks
#: it (scripts/build_trace.py), so it is metadata, not part of the claim.
FRAMES_LINE = re.compile(r"^\s*- \*\*Frames:\*\*")


def digest(text: str) -> str:
    """Hash of text with markers and **Frames:** lines dropped, formatting normalised."""
    lines = [line for line in text.splitlines() if not MARKER.match(line) and not FRAMES_LINE.match(line)]
    body = " ".join(lines)
    body = body.replace("**", "").replace("*", "")
    body = re.sub(r"\s+", " ", body).strip()
    return hashlib.sha256(body.encode()).hexdigest()[:10]


def _canon(node) -> str:
    """A syntax tree as text, stable across Python versions.

    Positions, ``ctx`` and empty or absent fields (which differ between
    versions, e.g. ``type_params``) are left out; everything else -- nesting,
    operators, decorators, docstrings -- is kept.
    """
    if isinstance(node, ast.AST):
        parts = []
        for field in node._fields:
            if field in ("ctx", "type_comment", "kind"):
                continue
            value = getattr(node, field, None)
            if value is None or (isinstance(value, list) and not value):
                continue
            parts.append(f"{field}={_canon(value)}")
        return f"{type(node).__name__}({','.join(parts)})"
    if isinstance(node, list):
        return "[" + ",".join(_canon(v) for v in node) + "]"
    return repr(node)


def _py_nodes(tree: ast.Module, name: str) -> list[ast.AST]:
    """Every definition of *name* (``A.b``): a property's getter and setter both."""
    body: list[ast.stmt] = tree.body
    parts = name.split(".")
    for depth, part in enumerate(parts):
        found = []
        for node in body:
            names = []
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                names = [node.name]
            elif isinstance(node, ast.Assign):
                names = [t.id for t in node.targets if isinstance(t, ast.Name)]
            elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
                names = [node.target.id]
            if part in names:
                found.append(node)
        if depth == len(parts) - 1:
            return found
        classes = [n for n in found if isinstance(n, ast.ClassDef)]
        if not classes:
            return []
        body = classes[0].body
    return []


def py_digest(source: str, name: str | None = None) -> str | None:
    """Hash of a Python module (*name* None) or of one definition in it, by syntax tree.

    None when the source does not parse or does not define *name*.
    """
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return None
    nodes = [tree] if name is None else _py_nodes(tree, name)
    if not nodes:
        return None
    body = "\n".join(_canon(n) for n in nodes)
    return hashlib.sha256(("py:" + body).encode()).hexdigest()[:10]


# -- resolving targets -------------------------------------------------------------

def slug(heading: str) -> str:
    """GitHub's anchor for a heading."""
    text = re.sub(r"[`*_]|\[([^\]]*)\]\([^)]*\)", r"\1", heading.strip().lower())
    text = "".join(ch for ch in text if ch in " -" or unicodedata.category(ch)[0] in "LN")
    return text.replace(" ", "-")


def _sections(path: Path) -> list[tuple[int, str, str, int, int]]:
    """(level, heading, slug, start, end) for each heading, by line index."""
    lines = path.read_text().splitlines()
    heads = []
    fence = False
    for i, line in enumerate(lines):
        if line.startswith("```"):
            fence = not fence
        if fence:
            continue
        if m := HEADING.match(line):
            heads.append((len(m.group(1)), m.group(2).strip(), i))
    out = []
    seen: dict[str, int] = {}
    for n, (level, text, start) in enumerate(heads):
        end = len(lines)
        for level2, _, start2 in heads[n + 1:]:
            if level2 <= level:
                end = start2
                break
        base = slug(text)
        k = seen.get(base, 0)
        seen[base] = k + 1
        out.append((level, text, base if k == 0 else f"{base}-{k}", start, end))
    return out


def section_text(path: Path, anchor: str) -> str | None:
    lines = path.read_text().splitlines()
    for _level, _text, s, start, end in _sections(path):
        if s == anchor:
            return "\n".join(lines[start:end])
    return None


def finding_sections(repo: Path, fid: str) -> list[tuple[Path, str]]:
    """Every consolidated section whose heading starts with the ID *fid*."""
    out = []
    for doc in sorted((repo / CONSOLIDATED).rglob("*.md")):
        if "_findings_staging" in doc.parts:
            continue
        for _level, text, s, _start, _end in _sections(doc):
            if text.startswith(fid + " ") or text == fid:
                out.append((doc, s))
    return out


def finding_section(repo: Path, fid: str) -> tuple[Path, str] | None:
    """The one section for *fid*; None when there is none or more than one."""
    found = finding_sections(repo, fid)
    return found[0] if len(found) == 1 else None


def python_symbol(path: Path, name: str) -> str | None:
    """Source of every definition of *name*, decorators included (for display)."""
    source = path.read_text()
    nodes = _py_nodes(ast.parse(source), name)
    if not nodes:
        return None
    lines = source.splitlines()
    out = []
    for node in nodes:
        first = min([getattr(node, "lineno"), *(d.lineno for d in getattr(node, "decorator_list", []))])
        out.append("\n".join(lines[first - 1:getattr(node, "end_lineno")]))
    return "\n\n".join(out)


def resolve(repo: Path, target: str) -> tuple[str | None, str]:
    """(upstream text or None, explanation) for a target."""
    if FINDING.match(target):
        sections = finding_sections(repo, target)
        if len(sections) > 1:
            where = ", ".join(f"{d.relative_to(repo)}#{a}" for d, a in sections)
            return None, f"the ID {target} heads more than one section: {where}"
        if not sections:
            return None, f"no consolidated section has the ID {target}"
        doc, anchor = sections[0]
        return section_text(doc, anchor), f"{doc.relative_to(repo)}#{anchor}"
    if "::" in target:
        file, name = target.split("::", 1)
        path = repo / file
        if not path.exists():
            return None, f"no such file {file}"
        text = python_symbol(path, name)
        return text, target if text is not None else f"{file} defines no {name}"
    if "#" in target:
        file, anchor = target.split("#", 1)
        path = repo / file
        if not path.exists():
            return None, f"no such file {file}"
        text = section_text(path, anchor)
        return text, target if text is not None else f"{file} has no heading #{anchor}"
    path = repo / target
    if not path.exists():
        return None, f"no such file {target}"
    if path.is_dir():
        return "\n".join(p.read_text(errors="ignore") for p in sorted(path.rglob("*")) if p.is_file()), target
    return path.read_text(errors="ignore"), target


def target_digest(repo: Path, target: str) -> tuple[str | None, str]:
    """(hash of the target now, or None; explanation)."""
    text, what = resolve(repo, target)
    if text is None:
        return None, what
    file = target.split("::", 1)[0] if "::" in target else target
    if file.endswith(".py") and not FINDING.match(target):
        name = target.split("::", 1)[1] if "::" in target else None
        if (d := py_digest((repo / file).read_text(), name)) is not None:
            return d, what
    return digest(text), what


# -- scanning ------------------------------------------------------------------------

def _files(repo: Path):
    for top in SCANNED:
        root = repo / top
        if root.is_file():
            yield root
        elif root.is_dir():
            for p in root.rglob("*"):
                if p.is_file() and p.suffix in (".md", ".py", ".json") \
                        and not (SKIP_PARTS & set(p.relative_to(repo).parts)):
                    yield p


def scan(repo: Path = REPO) -> list[Marker]:
    found = []
    for path in _files(repo):
        rel = str(path.relative_to(repo))
        if rel in EXAMPLES:
            continue
        if path.suffix == ".json":
            found.extend(_json_markers(path, rel))
            continue
        for n, line in enumerate(path.read_text(errors="ignore").splitlines(), 1):
            if (m := MARKER.match(line)) and not m.group("target").startswith("<"):
                found.append(Marker(rel, n, m.group("target"), m.group("digest")))
            elif (m := LOCAL.match(line)) and not m.group("target").startswith("<"):
                found.append(Marker(rel, n, m.group("target"), None, local=True))
    return found


def _json_edges(node, where=""):
    """(json path, entry) for every derives_from entry in a JSON document."""
    if isinstance(node, dict):
        for entry in node.get("derives_from") or []:
            yield where or "/", entry
        for key, value in node.items():
            if key != "derives_from":
                yield from _json_edges(value, f"{where}/{key}")
    elif isinstance(node, list):
        for i, value in enumerate(node):
            yield from _json_edges(value, f"{where}/{i}")


def _json_markers(path: Path, rel: str) -> list[Marker]:
    try:
        doc = json.loads(path.read_text())
    except (ValueError, OSError):
        return []
    return [
        Marker(f"{rel}#{where}", 0, entry["target"], entry.get("hash"))
        for where, entry in _json_edges(doc)
    ]


def _restamp_json(repo: Path, path: Path, quiet: bool) -> int:
    path = path.resolve()
    text = path.read_text()
    indent = 1 if text.startswith("{\n \"") else 2
    doc = json.loads(text)
    changed = 0
    for where, entry in _json_edges(doc):
        new, what = target_digest(repo, entry["target"])
        if new is None:
            print(f"{path.relative_to(repo)}#{where}: cannot re-stamp, {what}")
            continue
        if entry.get("hash") != new:
            if not quiet:
                upstream, _ = resolve(repo, entry["target"])
                print(f"--- {path.relative_to(repo)}#{where} derives from {what}; it now reads:\n{upstream}\n")
            entry["hash"] = new
            changed += 1
    path.write_text(json.dumps(doc, indent=indent, ensure_ascii=False) + "\n")
    return changed


def produces(path: Path) -> list[str]:
    try:
        return PRODUCES.findall(path.read_text(errors="ignore"))
    except OSError:
        return []


def check(repo: Path = REPO) -> list[str]:
    problems = []
    for m in scan(repo):
        if m.local:
            continue
        now, what = target_digest(repo, m.target)
        if now is None:
            problems.append(f"{m.where}: derives from {m.target}, which does not resolve: {what}")
        elif m.digest is not None and now != m.digest:
            problems.append(f"{m.where}: {m.target} changed since this was derived from it")
    return problems


def restamp(repo: Path, files: list[Path], *, quiet: bool = False) -> int:
    changed = 0
    for path in files:
        if path.suffix == ".json":
            changed += _restamp_json(repo, path, quiet)
            continue
        rel = str(path.resolve().relative_to(repo))
        lines = path.read_text().splitlines(keepends=True)
        for i, line in enumerate(lines):
            m = MARKER.match(line.rstrip("\n"))
            if not m or m.group("digest") is None:
                continue
            new, what = target_digest(repo, m.group("target"))
            if new is None:
                print(f"{rel}:{i + 1}: cannot re-stamp, {m.group('target')} does not resolve: {what}")
                continue
            if new == m.group("digest"):
                continue
            if not quiet:
                text, _ = resolve(repo, m.group("target"))
                print(f"--- {rel}:{i + 1} derives from {what}; it now reads:\n{text}\n")
            lines[i] = line.replace("@" + m.group("digest"), "@" + new)
            changed += 1
        path.write_text("".join(lines))
    return changed


def stamp(repo: Path, target: str) -> str:
    """The marker digest a target has now (for writing a new marker)."""
    now, what = target_digest(repo, target)
    if now is None:
        raise SystemExit(f"{target} does not resolve: {what}")
    return now


def graph(repo: Path = REPO) -> dict:
    edges = []
    for m in scan(repo):
        if m.local:
            edges.append({"from": m.path, "to": m.target, "hashed": False, "local": True})
            continue
        _, what = resolve(repo, m.target)
        edges.append({"from": m.path, "to": what if not what.startswith(("no ", m.target + " ")) else m.target,
                      "hashed": m.digest is not None})
    tools = []
    for path in _files(repo):
        if path.suffix == ".py" and (outs := produces(path)):
            rel = str(path.relative_to(repo))
            entry = {"tool": rel, "produces": outs,
                     "inputs": [e["to"] for e in edges if e["from"] == rel and not e["hashed"] and not e.get("local")]}
            if local := [e["to"] for e in edges if e["from"] == rel and e.get("local")]:
                entry["local_inputs"] = local
            tools.append(entry)
    edges.sort(key=lambda e: (e["from"], e["to"]))
    tools.sort(key=lambda t: t["tool"])
    return {
        "_generated_by": "scripts/markers.py graph -- do not hand-edit",
        "_note": "Every derivation edge in the repository, from the derives-from markers, and every tool with the files it produces. Facts about the repository that belong to no one file are in docs/README.md.",
        "tools": tools,
        "edges": [e for e in edges if e["hashed"]],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("check")
    r = sub.add_parser("restamp")
    r.add_argument("files", nargs="+", type=Path)
    r.add_argument("--quiet", action="store_true")
    s = sub.add_parser("stamp")
    s.add_argument("target")
    g = sub.add_parser("graph")
    g.add_argument("--output", type=Path, default=REPO / "ir" / "repo.json")
    args = parser.parse_args(argv)
    if args.cmd == "check":
        problems = check(REPO)
        print("\n".join(problems) or "all markers current")
        return 1 if problems else 0
    if args.cmd == "restamp":
        n = restamp(REPO, args.files, quiet=args.quiet)
        print(f"re-stamped {n} marker(s)")
        return 0
    if args.cmd == "stamp":
        print(stamp(REPO, args.target))
        return 0
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(graph(REPO), indent=1) + "\n")
    print(f"wrote {args.output}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
