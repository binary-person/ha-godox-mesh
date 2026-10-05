#!/usr/bin/env python3
"""Join everything that links the protocol to the code into ir/trace.json.

The traceability pages (docs/traceability/, rendered by
``scripts/generate_traceability.py``) read this file and nothing else. Every
link in it is derived mechanically, so a reviewer checking propagation only has
to judge meaning, never to find the links:

``protocol``
    Every command, surface entry and reply in ``protocol_spec.json``, with its
    builders or parsers (and the controller methods that call each), and the
    chain from each up through the library controller, the integration's link
    and the entity methods that reach it -- read from the call graph (AST):
    calls, callbacks registered with ``add_*``/``register_*``, and dispatcher
    signals (``async_dispatcher_send``/``async_dispatcher_connect`` of a
    ``SIGNAL_*``), so a ``number`` that acts through the light is on the chain.
``conclusions``
    Every conclusion in docs/consolidated/protocol.md, its evidence (its own
    markers), the code marked as derived from it (symbol level), the spec frames
    it constrains (its authored, checked ``**Frames:**`` line), and which of those
    frames have a path through the code with no marked point on it. A point is a
    library or integration definition (tests and ``research/`` do not count),
    matched by its fully-qualified name; a marker on a method covers it and the
    pure helpers it calls (downward), never its callers.
``capabilities``
    Catalogue field -> capability key (``generate_capabilities.py``) ->
    ``GodoxCapabilities`` attribute and the properties derived from it -> the
    entity code that reads it.
``settings``
    Each ``CONF_*`` option -> the ``GodoxNode`` attribute it fills -> the
    entity code that reads that attribute.
``tests``
    Which test files name each library and integration symbol.
``gaps``
    What the joins leave unconnected, per kind.
"""

# produces: ir/trace.json
# derives-from: src/godox_mesh_bt/protocol_spec.json
# derives-from: src/godox_mesh_bt
# derives-from: custom_components/godox_mesh
# derives-from: scripts/generate_capabilities.py
# derives-from: docs/consolidated/protocol.md
# derives-from: docs/consolidated/commands.md
# derives-from: ir/models.json
# derives-from: tests
# derives-from: tests_ha
# derives-from: scripts/markers.py
# (and every derivation marker in the repository, read through markers.scan)

from __future__ import annotations

import argparse
import ast
import functools
import importlib.util
import json
import re
import sys
from collections import defaultdict
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
OUT = REPO / "ir" / "trace.json"
SPEC = REPO / "src" / "godox_mesh_bt" / "protocol_spec.json"
PROTOCOL_PY = "src/godox_mesh_bt/protocol.py"
CONTROLLER_PY = "src/godox_mesh_bt/controller.py"
LINK_PY = "custom_components/godox_mesh/mesh.py"
HA_DIR = "custom_components/godox_mesh"
CAPS_PY = "custom_components/godox_mesh/capabilities.py"
GEN_CAPS = "scripts/generate_capabilities.py"
CONCLUSIONS_MD = "docs/consolidated/protocol.md"
MODELS_IR = REPO / "ir" / "models.json"
HEADING = re.compile(r"^#### ([A-Z]{2}-\d{2}) ")
FINDING = re.compile(r"^[A-Z]{2}-\d{2}$")
#: Home Assistant lifecycle hooks: they wire an entity up, they are not a step
#: on the way to a frame, so they are never a helper of anything.
LIFECYCLE = {"__init__", "async_added_to_hass", "async_will_remove_from_hass"}

_spec = importlib.util.spec_from_file_location("markers", REPO / "scripts" / "markers.py")
assert _spec and _spec.loader
markers = importlib.util.module_from_spec(_spec)
sys.modules.setdefault("markers", markers)
_spec.loader.exec_module(markers)


# -- the call graph ------------------------------------------------------------------


def _parse(path: str) -> ast.Module:
    return ast.parse((REPO / path).read_text())


def _functions(path: str) -> dict[str, ast.AST]:
    """Qualified name -> def, for module functions and class methods."""
    out: dict[str, ast.AST] = {}
    for node in _parse(path).body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            out[node.name] = node
        elif isinstance(node, ast.ClassDef):
            for child in node.body:
                if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    out[f"{node.name}.{child.name}"] = child
    return out


def _receiver(node: ast.AST) -> str:
    """Dotted text of an attribute's receiver: ``self._data.link`` -> that."""
    parts = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        parts.append(node.id)
    return ".".join(reversed(parts))


def _calls(fn: ast.AST) -> list[tuple[str, str]]:
    """(receiver, name) of every call in a def, lambdas included."""
    out = []
    for node in ast.walk(fn):
        if isinstance(node, ast.Call):
            f = node.func
            if isinstance(f, ast.Name):
                out.append(("", f.id))
            elif isinstance(f, ast.Attribute):
                out.append((_receiver(f.value), f.attr))
    return out


def _attrs(fn: ast.AST) -> list[tuple[str, str]]:
    """(receiver, name) of attribute reads -- properties are used without a call."""
    return [(_receiver(n.value), n.attr) for n in ast.walk(fn) if isinstance(n, ast.Attribute)]


def _callbacks(fn: ast.AST) -> list[tuple[str, str]]:
    """(registration call, callback method) for ``x.add_*(... self.m ...)``."""
    out = []
    for node in ast.walk(fn):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            if node.func.attr.startswith(("add_", "register_")):
                for arg in node.args:
                    if isinstance(arg, ast.Attribute) and _receiver(arg.value) == "self":
                        out.append((node.func.attr, arg.attr))
    return out


def _signals(node: ast.AST) -> set[str]:
    return {n.id for n in ast.walk(node) if isinstance(n, ast.Name) and n.id.startswith("SIGNAL_")}


def _dispatch(fn: ast.AST) -> tuple[set[str], list[tuple[str, str]]]:
    """(signals a def sends, (signal, self.method) pairs it connects)."""
    sends: set[str] = set()
    connects: list[tuple[str, str]] = []
    for node in ast.walk(fn):
        if not isinstance(node, ast.Call):
            continue
        f = node.func
        name = f.id if isinstance(f, ast.Name) else f.attr if isinstance(f, ast.Attribute) else ""
        # async_dispatcher_send(hass, signal, *args) / _connect(hass, signal, target)
        # ... or handed to the light through the runtime data,
        # async_tell_light(address, signal), which awaits its handler.
        if name == "async_dispatcher_send" and len(node.args) >= 2:
            sends |= _signals(node.args[1])
        elif name == "async_tell_light" and len(node.args) >= 2:
            sends |= _signals(node.args[1])
        elif name == "async_dispatcher_connect" and len(node.args) >= 3:
            target = node.args[2]
            if isinstance(target, ast.Attribute) and _receiver(target.value) == "self":
                connects += [(sig, target.attr) for sig in _signals(node.args[1])]
    # A handler table {SIGNAL_X: self.method} (GodoxRuntimeData.light_handlers).
    for node in ast.walk(fn):
        if isinstance(node, ast.Dict):
            for key, value in zip(node.keys, node.values):
                if (
                    key is not None
                    and isinstance(value, ast.Attribute)
                    and _receiver(value.value) == "self"
                ):
                    connects += [(sig, value.attr) for sig in _signals(key)]
    return sends, connects


def _entity_files() -> list[str]:
    return sorted(
        str(p.relative_to(REPO))
        for p in (REPO / HA_DIR).glob("*.py")
        if p.name not in {"mesh.py", "__init__.py"} or p.name == "__init__.py"
    )


def call_graph() -> dict:
    """Builder/parser -> controller methods -> link methods -> entity methods."""
    protocol = {n for n in _functions(PROTOCOL_PY) if "." not in n}
    controller = {k: v for k, v in _functions(CONTROLLER_PY).items() if k.startswith("GodoxController.")}
    link = {k: v for k, v in _functions(LINK_PY).items() if k.startswith("GodoxMeshLink.")}

    # controller method -> protocol functions it uses, transitively through self.*
    direct: dict[str, set[str]] = {}
    selfcalls: dict[str, set[str]] = {}
    for name, fn in controller.items():
        calls = _calls(fn)
        direct[name] = {n for r, n in calls if r == "" and n in protocol}
        selfcalls[name] = {f"GodoxController.{n}" for r, n in calls if r == "self" and f"GodoxController.{n}" in controller}

    def closure(name: str, seen: set[str]) -> set[str]:
        out = set(direct.get(name, ()))
        for callee in selfcalls.get(name, ()):
            if callee not in seen:
                out |= closure(callee, seen | {callee})
        return out

    uses = {name: closure(name, {name}) for name in controller}
    # protocol function -> protocol functions it calls (a builder built through
    # another: build_fx_command -> build_effect_command).
    pcalls: dict[str, set[str]] = {}
    for name, fn in _functions(PROTOCOL_PY).items():
        if "." not in name:
            pcalls[name] = {n for r, n in _calls(fn) if r == "" and n in protocol and n != name}
    via: dict[str, set[str]] = defaultdict(set)
    for f, gs in pcalls.items():
        for g in gs:
            via[g].add(f)
    # Protocol functions reached only through the generic V2 builder: attribute
    # the specific sub-command to the method by its SUB_* constant.
    controller_of: dict[str, set[str]] = defaultdict(set)
    for name, fns in uses.items():
        for f in fns:
            controller_of[f].add(name)

    # link method -> controller methods (self._controller.X), and callbacks the
    # controller calls back into (add_status_listener(self._on_status)).
    link_of: dict[str, set[str]] = defaultdict(set)
    for name, fn in link.items():
        for r, n in _calls(fn):
            if r.endswith("_controller") and f"GodoxController.{n}" in controller:
                link_of[f"GodoxController.{n}"].add(name)
        for reg, cb in _callbacks(fn):
            if f"GodoxController.{reg}" in controller:
                link_of["GodoxController._handle_response"].add(f"GodoxMeshLink.{cb}")

    # entity method -> link methods (anything.link.X / self._link.X), and
    # callbacks the link calls back into (register_status_handler(..., self._on_status)).
    entity_of: dict[str, set[str]] = defaultdict(set)
    # entity method -> entity methods it leads to: same-class calls, and the
    # receivers of the dispatcher signals it sends.
    down: dict[str, set[str]] = defaultdict(set)
    sends: dict[str, set[str]] = defaultdict(set)
    receivers: dict[str, set[str]] = defaultdict(set)
    defined: set[str] = set()
    # Methods of the shared runtime data (models.py), which every entity reaches
    # as ``self._data.X`` / ``data.X``: a step like a same-class call.
    shared = {n for n in _functions(f"{HA_DIR}/models.py") if n.startswith("GodoxRuntimeData.")}
    for path in _entity_files():
        fns = _functions(path)
        for name, fn in fns.items():
            qual = f"{Path(path).name}::{name}"
            defined.add(qual)
            for r, n in _calls(fn):
                if r.split(".")[-1] in {"link", "_link"} and f"GodoxMeshLink.{n}" in link:
                    entity_of[f"GodoxMeshLink.{n}"].add(qual)
            for reg, cb in _callbacks(fn):
                if f"GodoxMeshLink.{reg}" in link:
                    cls = name.split(".")[0]
                    entity_of["GodoxMeshLink._on_status"].add(f"{Path(path).name}::{cls}.{cb}")
            if "." not in name:
                continue
            cls = name.split(".")[0]
            sent, connected = _dispatch(fn)
            for sig, cb in connected:
                receivers[sig].add(f"{Path(path).name}::{cls}.{cb}")
            # A lifecycle hook wires the entity up; what it calls is not a step
            # on the way to a frame.
            if name.split(".")[1] in LIFECYCLE:
                continue
            down[qual] |= {f"{Path(path).name}::{cls}.{n}" for r, n in _calls(fn)
                           if r == "self" and f"{cls}.{n}" in fns and n not in LIFECYCLE}
            down[qual] |= {f"models.py::GodoxRuntimeData.{n}" for r, n in _calls(fn)
                           if r.split(".")[-1] in {"_data", "data"}
                           and f"GodoxRuntimeData.{n}" in shared}
            for sig in sent:
                sends[sig].add(qual)
    for sig, senders in sends.items():
        for sender in senders:
            down[sender] |= {r for r in receivers.get(sig, ()) if r in defined}
    direct_of: dict[str, set[str]] = defaultdict(set)
    for name, fns in direct.items():
        for f in fns:
            direct_of[f].add(name)
    # An entity method "reaches the link" if it, or anything it leads to, calls a
    # link method; the others it calls are pure helpers (``_mode_record``).
    reaching = {e for es in entity_of.values() for e in es}
    changed = True
    while changed:
        changed = False
        for k, ds in down.items():
            if k not in reaching and ds & reaching:
                reaching.add(k)
                changed = True

    def pure(sym: str, seen: frozenset) -> set[str]:
        out = set()
        for h in down.get(sym, ()):
            if h not in reaching and h not in seen:
                out |= {h} | pure(h, seen | {h})
        return out

    ctrl_helpers = {name: sorted(closure_ctrl(name, selfcalls)) for name in controller}
    return {
        "helpers_of": {k: sorted(v) for k in sorted(down) if (v := pure(k, frozenset({k})))},
        "down": {k: sorted(v) for k, v in sorted(down.items()) if v},
        "dispatch": {sig: {"senders": sorted(sends.get(sig, ())), "receivers": sorted(receivers.get(sig, ()))}
                     for sig in sorted(set(sends) | set(receivers))},
        "controller_helpers": {k: v for k, v in sorted(ctrl_helpers.items()) if v},
        "built_through": {k: sorted(v) for k, v in sorted(via.items())},
        "direct_of": {k: sorted(v) for k, v in sorted(direct_of.items())},
        "controller_of": {k: sorted(v) for k, v in sorted(controller_of.items())},
        "link_of": {k: sorted(v) for k, v in sorted(link_of.items())},
        "entity_of": {k: sorted(v) for k, v in sorted(entity_of.items())},
    }


def closure_ctrl(name: str, selfcalls: dict[str, set[str]]) -> set[str]:
    """Controller methods *name* calls on itself, transitively."""
    out: set[str] = set()
    todo = list(selfcalls.get(name, ()))
    while todo:
        n = todo.pop()
        if n not in out and n != name:
            out.add(n)
            todo += selfcalls.get(n, ())
    return out


def entities_reaching(links: list[str], graph: dict) -> list[str]:
    """Entity methods from which one of *links* is reached: those that call it,
    and everything that leads to them (same-class callers, dispatcher senders)."""
    found = {e for lk in links for e in graph["entity_of"].get(lk, [])}
    up: dict[str, set[str]] = defaultdict(set)
    for k, ds in graph["down"].items():
        for d in ds:
            up[d].add(k)
    todo = list(found)
    while todo:
        for caller in up.get(todo.pop(), ()):
            if caller not in found:
                found.add(caller)
                todo.append(caller)
    return sorted(found)


def chain(functions: list[str], graph: dict) -> dict:
    """Controller, link and entity symbols reached from protocol *functions*."""
    ctrl = sorted({c for f in functions for c in graph["controller_of"].get(f, [])})
    lnk = sorted({lk for c in ctrl for lk in graph["link_of"].get(c, [])})
    return {"controller": ctrl, "link": lnk, "entities": entities_reaching(lnk, graph)}


# -- the protocol surface ------------------------------------------------------------


def protocol_surface(spec: dict, graph: dict) -> list[dict]:
    rows = _protocol_rows(spec, graph)
    governing: dict[str, list[str]] = defaultdict(list)
    for cid, c in json.loads(MODELS_IR.read_text())["conclusions"].items():
        for frame in c.get("frames") or []:
            governing[frame].append(cid)
    sections = {"command": "commands", "surface": "surface", "reply": "replies"}
    headings = {}
    for line in (REPO / "docs" / "consolidated" / "commands.md").read_text().splitlines():
        h = re.match(r"^### `([a-z0-9_-]+)`", line)
        if h:
            headings[h.group(1)] = markers.slug(line[4:])
    fallback = {"surface": "beyond-the-byte-tables", "reply": "replies"}
    for row in rows:
        kind, key = row["id"].split(":", 1)
        entry = spec[sections[kind]][key]
        row["evidence"] = [e["target"] for e in entry.get("derives_from", [])]
        row["bytes"] = "docs/consolidated/commands.md#" + (headings[key] if kind == "command" else fallback[kind])
        row["reported_in"] = entry.get("reported_in", [])
        row["conclusions"] = sorted(governing.get(row["id"], []))
        row["helpers"] = sorted({h for e in row["entities"] for h in graph["helpers_of"].get(e, [])} - set(row["entities"]))
        row["callers"] = {f: sorted(set(graph["controller_of"].get(f, [])) | set(graph["direct_of"].get(f, []))
                                    | set(graph["built_through"].get(f, [])))
                          for f in row["functions"] + row.get("requested_by", [])}
    return rows


def _protocol_rows(spec: dict, graph: dict) -> list[dict]:
    rows = []
    for kind, cmd in spec["commands"].items():
        subs = sorted({v["sub"] for v in cmd.get("variants", {}).values()} | ({cmd["sub"]} if "sub" in cmd else set()))
        row = {"id": f"command:{kind}", "kind": "command", "subs": subs, "functions": cmd["builders"]}
        row.update(chain(cmd["builders"], graph))
        if cmd.get("sent_by"):
            # A generic builder (power on build_v2_command) reaches every
            # controller method; the spec names the ones that send this kind.
            row["controller"] = sorted(cmd["sent_by"])
            row["link"] = sorted({lk for c in row["controller"] for lk in graph["link_of"].get(c, [])})
            row["entities"] = entities_reaching(row["link"], graph)
        rows.append(row)
    for key, entry in spec["surface"].items():
        if key.startswith("_"):
            continue
        row = {"id": f"surface:{key}", "kind": "surface", "subs": [entry["sub"]], "functions": entry["builders"],
               "described_in": entry["described_in"]}
        # A builder only another builder calls is sent through that one.
        row.update(chain(entry["builders"] + entry.get("sent_through", []), graph))
        rows.append(row)
    for key, entry in spec["replies"].items():
        if key.startswith("_"):
            continue
        # A reply is parsed where the controller receives it, then reaches the
        # integration two ways: back to whoever awaited the request that asked
        # for it, and (status records) through the status listener callbacks.
        parsed_in = sorted({c for f in entry["parsers"] for c in graph["direct_of"].get(f, [])})
        asked = chain(entry.get("requested_by", []), graph)
        via_callback = sorted({lk for c in parsed_in for lk in graph["link_of"].get(c, [])})
        if key != "status-record":
            via_callback = []
        link = sorted(set(asked["link"]) | set(via_callback))
        entities = entities_reaching(link, graph)
        rows.append({"id": f"reply:{key}", "kind": "reply", "subs": entry.get("subs", []),
                     "functions": entry["parsers"], "requested_by": entry.get("requested_by", []),
                     "controller": sorted(set(parsed_in) | set(asked["controller"])),
                     "link": link, "entities": entities})
    return rows


# -- conclusions ---------------------------------------------------------------------


@functools.cache
def _definitions(path: str) -> list[tuple[int, str]]:
    out: list[tuple[int, str]] = []

    def walk(node: ast.AST, prefix: str) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                name = f"{prefix}{child.name}"
                first = min([child.lineno, *(d.lineno for d in child.decorator_list)])
                out.append((first, name))
                walk(child, f"{name}.")
            elif isinstance(child, (ast.Assign, ast.AnnAssign)) and not prefix:
                targets = child.targets if isinstance(child, ast.Assign) else [child.target]
                out.extend((child.lineno, t.id) for t in targets if isinstance(t, ast.Name))

    walk(_parse(path), "")
    return sorted(out)


@functools.cache
def _spans(path: str) -> list[tuple[int, int, str]]:
    """(first line, last line, qualified name) of every def and class."""
    out: list[tuple[int, int, str]] = []

    def walk(node: ast.AST, prefix: str) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                name = f"{prefix}{child.name}"
                first = min([child.lineno, *(d.lineno for d in child.decorator_list)])
                out.append((first, child.end_lineno or first, name))
                walk(child, f"{name}.")

    walk(_parse(path), "")
    return out


def _symbol(path: str, line: int) -> str:
    """The definition a marker on *line* belongs to.

    The next definition, when only markers, comments and blank lines stand
    between (however long the block); otherwise the innermost definition the
    marker sits inside; otherwise none (module level).
    """
    lines = (REPO / path).read_text().splitlines()
    for first, name in _definitions(path):
        if first > line:
            between = lines[line:first - 1]
            if all(not t.strip() or t.lstrip().startswith("#") for t in between):
                return name
            break
    inside = [(first, name) for first, last, name in _spans(path) if first <= line <= last]
    return max(inside)[1] if inside else ""


LAYERS = (("research", "src/godox_mesh_bt/research/"), ("library", "src/godox_mesh_bt/"),
          ("integration", "custom_components/godox_mesh/"), ("tests", "tests/"), ("tests", "tests_ha/"))
#: The layers whose markers are code that honours a conclusion.
CODE_LAYERS = {"library", "integration"}


def _layer(path: str) -> str | None:
    if "/_lib/" in path:
        return None
    return next((name for name, prefix in LAYERS if path.startswith(prefix)), None)


def code_markers() -> list[dict]:
    out = []
    for m in markers.scan(REPO):
        path = str(m.path)
        if path.endswith(".py") and _layer(path):
            out.append({"path": path, "line": m.line, "symbol": _symbol(path, m.line),
                        "target": m.target, "layer": _layer(path)})
    return out


def _qualify(sym: str, layer: str) -> str:
    """A chain symbol as ``path::Name``, the way a marker's symbol is written."""
    if layer == "function":
        return f"{PROTOCOL_PY}::{sym}"
    if layer == "controller":
        return f"{CONTROLLER_PY}::{sym}"
    if layer == "link":
        return f"{LINK_PY}::{sym}"
    return f"{HA_DIR}/{sym}"


def coverage(row: dict, graph: dict, marked: set[str]) -> dict:
    """Whether every path through *row*'s chain carries a marked point.

    A path runs entity -> ... -> entity -> link -> controller -> builder/parser.
    A point counts for itself, and for an entity or controller method also the
    pure helpers it calls. Returns the uncovered entry points and, per layer,
    whether any point is marked at all.
    """
    fns = row["functions"] + row.get("requested_by", [])
    ctrls, links, ents = row["controller"], row["link"], row["entities"]
    helpers = graph["helpers_of"]
    chelpers = graph["controller_helpers"]
    memo: dict[tuple[str, str], bool] = {}

    def fn_ok(f: str) -> bool:
        return _qualify(f, "function") in marked

    def ctrl_ok(c: str) -> bool:
        if _qualify(c, "controller") in marked or any(_qualify(h, "controller") in marked for h in chelpers.get(c, [])):
            return True
        succ = [f for f in fns if c in graph["controller_of"].get(f, []) or c in graph["direct_of"].get(f, [])]
        return bool(succ) and all(fn_ok(f) for f in succ)

    def link_ok(lk: str) -> bool:
        if _qualify(lk, "link") in marked:
            return True
        succ = [c for c in ctrls if lk in graph["link_of"].get(c, [])]
        return bool(succ) and all(ctrl_ok(c) for c in succ)

    def ent_ok(e: str) -> bool:
        key = ("e", e)
        if key in memo:
            return memo[key]
        memo[key] = False  # a cycle adds no coverage
        ok = _qualify(e, "entity") in marked or any(_qualify(h, "entity") in marked for h in helpers.get(e, []))
        if not ok:
            nxt = [d for d in graph["down"].get(e, []) if d in ents]
            lks = [lk for lk in links if e in graph["entity_of"].get(lk, [])]
            ok = bool(nxt or lks) and all(ent_ok(d) for d in nxt) and all(link_ok(lk) for lk in lks)
        memo[key] = ok
        return ok

    led_to = {d for e in ents for d in graph["down"].get(e, []) if d in ents}
    if ents:
        entries = [("entity", e) for e in ents if e not in led_to]
        entries = entries or [("entity", e) for e in ents]
    elif links:
        entries = [("link", lk) for lk in links]
    elif ctrls:
        entries = [("controller", c) for c in ctrls]
    else:
        entries = [("function", f) for f in fns]
    check = {"entity": ent_ok, "link": link_ok, "controller": ctrl_ok, "function": fn_ok}
    uncovered = [sym for layer, sym in entries if not check[layer](sym)]
    library = [_qualify(f, "function") for f in fns] + [
        _qualify(x, "controller") for c in ctrls for x in [c, *chelpers.get(c, [])]]
    integration = [_qualify(lk, "link") for lk in links] + [
        _qualify(x, "entity") for e in ents for x in [e, *helpers.get(e, [])]]
    return {"uncovered": sorted(uncovered),
            "library": any(x in marked for x in library),
            "integration": any(x in marked for x in integration)}


def chain_symbols(row: dict) -> set[str]:
    """Every point of a row's chain, qualified."""
    return ({_qualify(f, "function") for f in row["functions"] + row.get("requested_by", [])}
            | {_qualify(c, "controller") for c in row["controller"]}
            | {_qualify(lk, "link") for lk in row["link"]}
            | {_qualify(e, "entity") for e in row["entities"]})


def conclusions(surface: list[dict], marks: list[dict], graph: dict) -> list[dict]:
    ir = json.loads(MODELS_IR.read_text())["conclusions"]
    text = (REPO / CONCLUSIONS_MD).read_text().splitlines()
    owner: dict[int, str] = {}
    group: dict[str, str] = {}
    current = None
    section = ""
    for number, line in enumerate(text, 1):
        h = HEADING.match(line)
        if h:
            current = h.group(1)
            group[current] = section
        elif line.startswith("### "):
            current = None
            section = line[4:].strip()
        elif line.startswith("## "):
            current = None
            section = ""
        if current:
            owner[number] = current
    evidence: dict[str, list[str]] = defaultdict(list)
    for m in markers.scan(REPO):
        if str(m.path) == CONCLUSIONS_MD and m.line in owner:
            evidence[owner[m.line]].append(m.target)
    by_id = {r["id"]: r for r in surface}
    rows = []
    for cid in sorted(ir):
        c = ir[cid]
        marked = [m for m in marks if m["target"] == cid]
        honouring = {f"{m['path']}::{m['symbol']}" for m in marked if m["layer"] in CODE_LAYERS and m["symbol"]}
        frames = c.get("frames") or []
        uncovered, layers, outside, paths = [], {}, [], {}
        for f in frames:
            cov = coverage(by_id[f], graph, honouring)
            if cov["uncovered"]:
                uncovered.append(f)
                paths[f] = cov["uncovered"]
            layers[f] = [name for name in ("library", "integration") if cov[name]]
        for r in surface:
            if r["id"] in frames:
                continue
            for sym in sorted(honouring & chain_symbols(r)):
                outside.append(f"{r['id']} {sym.split('/')[-1]}")
        rows.append({
            "id": cid, "title": c["title"], "group": group.get(cid, ""), "applies_to": c["applies_to"],
            "evidence": sorted(set(evidence[cid])),
            "code": sorted(({"path": m["path"], "symbol": m["symbol"], "layer": m["layer"]} for m in marked),
                           key=lambda x: (x["layer"], x["path"], x["symbol"])),
            "frames": frames,
            "frames_marked_in": layers,
            "frames_without_a_marked_point": uncovered,
            "unmarked_paths_from": paths,
            "code_outside_its_frames": outside,
        })
    return rows


# -- capabilities --------------------------------------------------------------------


def _fields_in(node: ast.AST, product: str, helpers: dict[str, set[str]], local: dict[str, set[str]]) -> set[str]:
    """Catalogue fields an expression reads, through locals and helpers."""
    out: set[str] = set()
    for n in ast.walk(node):
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == "get" and n.args:
            if isinstance(n.args[0], ast.Constant) and isinstance(n.args[0].value, str):
                if isinstance(n.func.value, ast.Name) and n.func.value.id == product:
                    out.add(n.args[0].value)
                elif isinstance(n.func.value, ast.Name) and n.func.value.id in local:
                    out |= local[n.func.value.id]
        elif isinstance(n, ast.Subscript) and isinstance(n.value, ast.Name) and n.value.id == product:
            if isinstance(n.slice, ast.Constant):
                out.add(str(n.slice.value))
        elif isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id in helpers:
            out |= helpers[n.func.id]
            for arg in n.args[1:]:
                if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                    out.add(arg.value)
        elif isinstance(n, ast.Name) and n.id in local:
            out |= local[n.id]
    return out


def capability_sources() -> dict[str, list[str]]:
    """Capability key -> catalogue fields it is built from (generate_capabilities.py)."""
    tree = _parse(GEN_CAPS)
    helpers: dict[str, set[str]] = {}
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.args.args and node.args.args[0].arg == "product":
            helpers[node.name] = set()
    for _ in range(3):
        for node in tree.body:
            if isinstance(node, ast.FunctionDef) and node.name in helpers:
                helpers[node.name] = _fields_in(node, "product", helpers, {})
    main = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "main")
    other_inputs = {"defaults": "model-notes.json", "note_text": "model-notes.json", "chips": "firmware coverage",
                    "while_off": "mcu-families.json", "boots_on": "mcu-families.json"}
    local: dict[str, set[str]] = {}
    out: dict[str, list[str]] = {}
    for node in ast.walk(main):
        if isinstance(node, ast.Assign):
            for t in node.targets:
                names = [t] if isinstance(t, ast.Name) else list(t.elts) if isinstance(t, ast.Tuple) else []
                for name in names:
                    if isinstance(name, ast.Name):
                        local[name.id] = _fields_in(node.value, "product", helpers, local)
            if (len(node.targets) == 1 and isinstance(node.targets[0], ast.Subscript)
                    and isinstance(node.value, ast.Dict)):
                for k, v in zip(node.value.keys, node.value.values):
                    if isinstance(k, ast.Constant):
                        fields = _fields_in(v, "product", helpers, local)
                        fields |= {f"({src})" for n in ast.walk(v) if isinstance(n, ast.Name)
                                   for name, src in other_inputs.items() if n.id == name}
                        out[str(k.value)] = sorted(fields)
    return out


def capability_attributes() -> tuple[dict[str, list[str]], dict[str, list[str]]]:
    """(attribute -> capability keys it reads, property -> attributes it reads)."""
    tree = _parse(CAPS_PY)
    attrs: dict[str, list[str]] = {}
    props: dict[str, list[str]] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "GodoxCapabilities":
            for kw in node.keywords:
                keys = set()
                for n in ast.walk(kw.value):
                    if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == "get":
                        if n.args and isinstance(n.args[0], ast.Constant):
                            keys.add(n.args[0].value)
                    elif isinstance(n, ast.Subscript) and isinstance(n.slice, ast.Constant) \
                            and isinstance(n.value, ast.Name) and n.value.id == "entry":
                        keys.add(n.slice.value)
                if kw.arg is not None:
                    attrs[kw.arg] = sorted(keys)
        if isinstance(node, ast.ClassDef) and node.name == "GodoxCapabilities":
            for fn in node.body:
                if isinstance(fn, ast.FunctionDef):
                    reads = {n.attr for n in ast.walk(fn) if isinstance(n, ast.Attribute)
                             and isinstance(n.value, ast.Name) and n.value.id == "self"}
                    props[fn.name] = sorted(reads)
    return attrs, props


def capability_readers() -> dict[str, list[str]]:
    """Capability attribute/property -> integration symbols that read it."""
    readers: dict[str, set[str]] = defaultdict(set)
    for path in _entity_files():
        if path == CAPS_PY:
            continue
        for name, fn in _functions(path).items():
            for n in ast.walk(fn):
                if isinstance(n, ast.Attribute):
                    recv = _receiver(n.value)
                    if recv.endswith("capabilities") or recv.split(".")[-1] == "caps":
                        readers[n.attr].add(f"{Path(path).name}::{name}")
    return {k: sorted(v) for k, v in sorted(readers.items())}


def capabilities() -> list[dict]:
    sources = capability_sources()
    attrs, props = capability_attributes()
    readers = capability_readers()
    rows = []
    def derived_from(name: str, seen: frozenset = frozenset()) -> set[str]:
        direct = {p for p, reads in props.items() if name in reads and p not in seen}
        out = set(direct)
        for p in direct:
            out |= derived_from(p, seen | direct | {name})
        return out

    for attr, keys in sorted(attrs.items()):
        derived = sorted(p for p in derived_from(attr) if not p.startswith("_"))
        rows.append({
            "attribute": attr,
            "keys": keys,
            "catalogue_fields": sorted({f for k in keys for f in sources.get(k, [])}) or ["(constant)"],
            "derived": derived,
            "read_by": sorted({r for name in [attr, *derived] for r in readers.get(name, [])}),
        })
    return rows


# -- settings ------------------------------------------------------------------------


def _option_read(value: ast.AST, conf: dict) -> tuple[str, str | None] | None:
    """(CONF_X, default) when *value* reads option CONF_X as its outermost access.

    ``bool(opts.get(CONF_X, d))``, ``node[CONF_X]``, ``setting(node, CONF_X, d)``
    and ``a or b`` of those; ``entry.data[CONF_MESH]["node_address"]`` reads the
    literal key, not ``CONF_MESH``.
    """
    while isinstance(value, ast.Call) and isinstance(value.func, ast.Name) \
            and value.func.id in {"bool", "int", "str", "float"} and value.args:
        value = value.args[0]
    if isinstance(value, ast.BoolOp):
        for v in value.values:
            if (found := _option_read(v, conf)) is not None:
                return found
        return None
    if isinstance(value, ast.Call) and isinstance(value.func, ast.Attribute) and value.func.attr == "get" \
            and value.args and isinstance(value.args[0], ast.Name) and value.args[0].id in conf:
        default = ast.unparse(value.args[1]) if len(value.args) > 1 else None
        return value.args[0].id, default
    if isinstance(value, ast.Subscript) and isinstance(value.slice, ast.Name) and value.slice.id in conf:
        return value.slice.id, None
    if isinstance(value, ast.Call) and isinstance(value.func, ast.Name):
        for i, arg in enumerate(value.args):
            if isinstance(arg, ast.Name) and arg.id in conf:
                default = ast.unparse(value.args[i + 1]) if len(value.args) > i + 1 else None
                return arg.id, default
    return None


def settings() -> list[dict]:
    const = _parse(f"{HA_DIR}/const.py")
    conf = {}
    for node in const.body:
        target = node.target if isinstance(node, ast.AnnAssign) else (node.targets[0] if isinstance(node, ast.Assign) else None)
        value = getattr(node, "value", None)
        if isinstance(target, ast.Name) and target.id.startswith("CONF_") and isinstance(value, ast.Constant):
            conf[target.id] = value.value
    # GodoxNode(attr=<read of CONF_X>) in entry_options.py
    node_attr: dict[str, str] = {}
    defaults: dict[str, set[str]] = defaultdict(set)
    for n in ast.walk(_parse(f"{HA_DIR}/entry_options.py")):
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id == "GodoxNode":
            for kw in n.keywords:
                if kw.arg and (found := _option_read(kw.value, conf)) is not None:
                    node_attr[found[0]] = kw.arg
                    if found[1] is not None:
                        defaults[found[0]].add(found[1])
    in_form = set()
    for n in ast.walk(_parse(f"{HA_DIR}/config_flow.py")):
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr in {"Required", "Optional"}:
            if n.args and isinstance(n.args[0], ast.Name) and n.args[0].id in conf:
                in_form.add(n.args[0].id)
    readers: dict[str, set[str]] = defaultdict(set)
    for path in _entity_files():
        for name, fn in _functions(path).items():
            for n in ast.walk(fn):
                if isinstance(n, ast.Attribute) and _receiver(n.value).split(".")[-1] in {"node", "_node"}:
                    readers[n.attr].add(f"{Path(path).name}::{name}")
    # Options read straight from the entry (entry.data / entry.options / a node
    # dict) rather than through a GodoxNode attribute.
    direct: dict[str, set[str]] = defaultdict(set)
    for path in (f"{HA_DIR}/__init__.py", f"{HA_DIR}/config_flow.py", f"{HA_DIR}/entry_options.py"):
        for name, fn in _functions(path).items():
            for n in ast.walk(fn):
                if isinstance(n, ast.Name) and n.id in conf:
                    direct[n.id].add(f"{Path(path).name}::{name}")
    rows = []
    for name, key in sorted(conf.items()):
        attr = node_attr.get(name)
        rows.append({"option": name, "key": key, "in_settings_form": name in in_form,
                     "node_attribute": attr, "default": sorted(defaults.get(name, ())),
                     "read_by": sorted(readers.get(attr, ())) if attr else [],
                     "used_in": sorted(direct.get(name, ()))})
    return rows


# -- tests ---------------------------------------------------------------------------


def test_references(symbols: set[str]) -> dict[str, list[str]]:
    """Symbol short name -> test files that name it."""
    refs: dict[str, set[str]] = defaultdict(set)
    short = {s.split("::")[-1].split(".")[-1] for s in symbols}
    for path in sorted([*REPO.glob("tests/*.py"), *REPO.glob("tests_ha/*.py")]):
        names = {n.attr if isinstance(n, ast.Attribute) else n.id
                 for n in ast.walk(ast.parse(path.read_text())) if isinstance(n, (ast.Attribute, ast.Name))}
        for s in short & names:
            refs[s].add(str(path.relative_to(REPO)))
    return {k: sorted(v) for k, v in sorted(refs.items())}


# -- gaps ----------------------------------------------------------------------------


def gaps(surface: list[dict], concl: list[dict], caps: list[dict], sets: list[dict], graph: dict,
         spec: dict) -> dict:
    link_used = {lk for r in surface for lk in r["link"]}
    link_all = {k for k in _functions(LINK_PY) if k.startswith("GodoxMeshLink.") and not k.split(".")[1].startswith("_")}
    named = set()
    for cmd in spec["commands"].values():
        named |= set(cmd["builders"])
    for key, entry in spec["surface"].items():
        if not key.startswith("_"):
            named |= set(entry["builders"])
    for key, entry in spec["replies"].items():
        if not key.startswith("_"):
            named |= set(entry["parsers"]) | set(entry.get("requested_by", []))
    called = set(graph["controller_of"]) | set(graph["direct_of"])
    # a function another called function builds through is called too
    changed = True
    while changed:
        changed = False
        for g, users in graph["built_through"].items():
            if g not in called and set(users) & called:
                called.add(g)
                changed = True
    honoured = {c["id"] for c in concl if any(x["layer"] in CODE_LAYERS for x in c["code"])}
    return {
        "frames_with_no_evidence": sorted(r["id"] for r in surface if not r["evidence"]),
        "frames_the_integration_never_sends": sorted(r["id"] for r in surface if r["kind"] != "reply" and not r["entities"]),
        "replies_the_integration_never_reads": sorted(r["id"] for r in surface if r["kind"] == "reply" and not r["entities"]),
        "builders_nothing_calls": sorted(named - called),
        "conclusions_no_code_marks": sorted(c["id"] for c in concl if c["id"] not in honoured),
        "conclusions_marked_only_in_tests_or_research": sorted(
            c["id"] for c in concl if c["id"] not in honoured and c["code"]),
        "conclusion_frames_without_a_marked_point": sorted(f"{c['id']} {f}" for c in concl for f in c["frames_without_a_marked_point"]),
        "code_marked_outside_its_conclusions_frames": sorted(f"{c['id']} {x}" for c in concl for x in c["code_outside_its_frames"]),
        "capability_attributes_no_entity_reads": sorted(c["attribute"] for c in caps if not c["read_by"]),
        "capability_attributes_without_a_catalogue_field": sorted(c["attribute"] for c in caps if c["catalogue_fields"] == ["(constant)"]),
        "options_not_in_the_settings_form": sorted(s["option"] for s in sets if not s["in_settings_form"]),
        "options_without_a_node_attribute": sorted(s["option"] for s in sets if not s["node_attribute"]),
        "options_no_entity_reads": sorted(s["option"] for s in sets if not s["read_by"] and not s["used_in"]),
        "options_with_conflicting_defaults": sorted(s["option"] for s in sets if len(s["default"]) > 1),
        "public_link_methods_on_no_protocol_chain": sorted(link_all - link_used),
    }


def build() -> dict:
    spec = json.loads(SPEC.read_text())
    graph = call_graph()
    surface = protocol_surface(spec, graph)
    marks = code_markers()
    concl = conclusions(surface, marks, graph)
    caps = capabilities()
    sets = settings()
    symbols = {s for r in surface for s in r["functions"] + r["controller"] + r["link"] + r["entities"]}
    return {
        "_generated_by": "scripts/build_trace.py -- do not hand-edit",
        "_note": "Every mechanical link from the protocol to the code. Rendered into docs/traceability/ by scripts/generate_traceability.py.",
        "protocol": surface,
        "conclusions": concl,
        "capabilities": caps,
        "settings": sets,
        "tests": test_references(symbols),
        "gaps": gaps(surface, concl, caps, sets, graph, spec),
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--output", type=Path, default=OUT)
    args = ap.parse_args(argv)
    args.output.write_text(json.dumps(build(), indent=1, ensure_ascii=False) + "\n")
    print(f"wrote {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
