#!/usr/bin/env python3
"""Reproduce the main-MCU audit (docs/firmware/mcu/README.md) from the published images.

Run from the repository root::

    uv run python tools/mcu_audit/audit.py <subcommand> [--corpus DIR] ...

The images are vendor material and are never committed; by default they are
read from ``nocommit/firmware/`` (see tools/mcu_audit/README.md).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import struct
import sys
from collections import defaultdict
from dataclasses import dataclass, field
from functools import cached_property
from pathlib import Path
from typing import NamedTuple

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fwlib  # noqa: E402
from fwlib import Insn  # noqa: E402

REPO = Path(__file__).resolve().parents[2]
DEFAULT_CORPUS = REPO / "nocommit" / "firmware"
FAMILIES_JSON = REPO / "docs" / "firmware" / "mcu-families.json"
SERVED_DIRS = ("mcu_lk8620", "mcu_lk8720", "mcu_lk8728b")
LOOSE = ("ML80BiV105.bin", "SL200RF_V113.bin", "SL300RF_V113.bin", "ul150.bin")

#: Instructions fingerprinted: the FE and F0 handlers, and the first A0 builder.
FP_WINDOWS = {"FE": 20, "F0": 30, "A0": 40}

_REG = r"(r\d+|ip|lr|sb|sl|fp)"


# -- the corpus -------------------------------------------------------------------

def corpus_images(root: Path) -> list[Path]:
    """The served images by chip directory, then the loose ones, as the audit ordered them."""
    out: list[Path] = []
    for d in SERVED_DIRS:
        out += sorted((root / d).glob("*.bin"))
    out += [root / name for name in LOOSE if (root / name).exists()]
    return out


def radio_id(path: Path) -> str | None:
    """The radioId prefix a served image's file name starts with (``00AD_LE300Bi.bin``)."""
    m = re.match(r"([0-9A-F]{4})_", path.name)
    return m.group(1) if m else None


# -- the receive dispatcher ---------------------------------------------------------

class Case(NamedTuple):
    target: int
    kind: str = ""      # "" branch target, "ft" fall-through past a bne, "tb" tbb/tbh entry

    def __str__(self) -> str:
        return {"ft": f"ft:{self.target:x}", "tb": f"{self.target:x}(tb)"}.get(self.kind, f"{self.target:x}")


Dispatcher = tuple[int, dict[int, Case]]


def _branch_target(op_str: str) -> int:
    return int(op_str.lstrip("#"), 16)


def find_dispatchers(data: bytes, insns: list[Insn], window: int = 0x100,
                     base: int = fwlib.BASE) -> list[Dispatcher]:
    """Sub-command dispatchers: chains of ``cmp reg,#0xE0..0xFF`` and ``tbb``/``tbh`` tables
    whose index is the sub-command minus a base in ``0xD0..0xFF``, merged when they lie
    within ``window`` bytes of each other. Only groups that handle ``F0`` and at least
    three sub-commands are returned; the first case seen for a value wins.
    """
    events: list[tuple[int, dict[int, Case]]] = []
    for idx, insn in enumerate(insns):
        m = re.match(_REG + r", #0x([0-9a-f]+)$", insn.op_str)
        if insn.mnemonic in ("cmp", "cmp.w") and m and 0xE0 <= int(m.group(2), 16) <= 0xFF:
            value = int(m.group(2), 16)
            nxt = insns[idx + 1] if idx + 1 < len(insns) else None
            if nxt and nxt.mnemonic.startswith("beq"):
                case = Case(_branch_target(nxt.op_str))
            elif nxt and nxt.mnemonic.startswith("bne") and idx + 2 < len(insns):
                ft = insns[idx + 2]
                case = Case(_branch_target(ft.op_str)) if ft.mnemonic in ("b", "b.w") else Case(ft.address, "ft")
            else:
                continue
            events.append((insn.address, {value: case}))
        if insn.mnemonic in ("tbb", "tbh"):
            reg = insn.op_str.split(",")[1].strip().rstrip("]").split(",")[0]
            sub = count = None
            for j in range(idx - 1, max(idx - 6, 0), -1):
                k = insns[j]
                mm = re.match(r"(\w+), (?:(\w+), )?#((?:0x)?[0-9a-f]+)$", k.op_str)
                if not mm or mm.group(1) != reg:
                    continue
                if k.mnemonic in ("cmp", "cmp.w") and count is None:
                    count = int(mm.group(3), 0)
                if k.mnemonic in ("subs", "sub", "sub.w", "subs.w") and sub is None:
                    sub = int(mm.group(3), 0)
            if sub is None or count is None or not 0xD0 <= sub <= 0xFF:
                continue
            table = insn.address + 4
            off = table - base
            cases = {}
            for e in range(count + 1 if count < 16 else 16):
                if insn.mnemonic == "tbb":
                    step = data[off + e]
                else:
                    step = struct.unpack_from("<H", data, off + 2 * e)[0]
                cases[sub + e] = Case(table + 2 * step, "tb")
            events.append((insn.address, cases))
    groups: list[list] = []
    for address, cases in events:
        if groups and address - groups[-1][1] < window:
            groups[-1][1] = address
            for k, v in cases.items():
                groups[-1][2].setdefault(k, v)
        else:
            groups.append([address, address, dict(cases)])
    return [(g[0], g[2]) for g in groups if 0xF0 in g[2] and len(g[2]) >= 3]


def main_dispatcher(dispatchers: list[Dispatcher]) -> Dispatcher | None:
    """The UART receive dispatcher: the first one handling E0, FD or FE and not E1.

    E1 marks the separate dispatcher some images have for the Bluetooth chip's
    replies; it is never the one that receives the phone's vendor frames.
    """
    for address, cases in dispatchers:
        if any(k in cases for k in (0xE0, 0xFD, 0xFE)) and 0xE1 not in cases:
            return address, cases
    return None


# -- report builders -----------------------------------------------------------------

def report_builders(insns: list[Insn], values: tuple[int, ...] = (0xA0, 0xA3)) -> list[tuple[int, int]]:
    """``(address, value)`` for each ``mov rX,#value`` stored with ``strb rX`` within three
    instructions: the first byte of an A0 (state) or A3 (effect) report being built."""
    out = []
    for k, insn in enumerate(insns):
        m = re.match(r"(\w+), #(0x[0-9a-f]+)$", insn.op_str)
        if insn.mnemonic in ("movs", "mov.w", "mov") and m and int(m.group(2), 16) in values:
            reg = m.group(1)
            for j in range(k + 1, min(k + 4, len(insns))):
                if insns[j].mnemonic.startswith("strb") and insns[j].op_str.startswith(reg + ","):
                    out.append((insn.address, int(m.group(2), 16)))
                    break
    return out


# -- fingerprints --------------------------------------------------------------------

def normalise(data: bytes, start: int, n: int, base: int = fwlib.BASE) -> list[str]:
    """``n`` instructions at ``start`` with everything that moves between builds masked:
    literal-pool loads become ``LIT``, call targets ``FN``, other branch targets are
    made relative to the branch."""
    out = []
    for insn in fwlib.disasm(data, start, n * 4, base):
        if len(out) >= n:
            break
        if fwlib.literal_address(insn) is not None:
            out.append(f"{insn.mnemonic} {insn.dest},LIT")
            continue
        ops = insn.op_str
        if (insn.mnemonic.startswith(("b", "cb")) and "#0x" in ops
                and not insn.mnemonic.startswith(("bic", "bfi", "bfc"))):
            if insn.mnemonic in ("bl", "blx"):
                ops = "FN"
            else:
                ops = re.sub(r"#0x([0-9a-f]+)", lambda mm: "#%+d" % (int(mm.group(1), 16) - insn.address), ops)
        out.append(f"{insn.mnemonic} {ops}")
    return out


def fingerprint(lines: list[str]) -> str:
    return hashlib.sha1("\n".join(lines).encode()).hexdigest()[:10]


# -- the C1 semantic check -----------------------------------------------------------

@dataclass
class FlagOnly:
    """The C1 ("flag-only power") pattern, checked in one image."""
    fe: int
    flag_only: bool                 # FE: PWR = 1 & ~frame[1] (or ^1), nothing saved
    pwr: int | None = None          # the power flag FE writes
    f0_sets_power: bool = False     # F0 stores constant 1 to PWR
    state: int | None = None        # the first variable F0 stores a halfword to
    report: int | None = None       # A0 builder that reads STATE
    report_read: int | None = None  # the instruction that reads it

    @property
    def passes(self) -> bool:
        return self.flag_only and self.f0_sets_power and self.report is not None


def _prologue_regs(data: bytes, dispatcher: int, base: int) -> dict[str, tuple[str, int]]:
    regs: dict[str, tuple[str, int]] = {}
    for insn in fwlib.ins_before(data, dispatcher, 40, base):
        value = fwlib.literal(data, insn, base)
        if value is not None:
            regs[insn.dest] = ("lit", value)
        m = re.match(r"\w+, #(0x[0-9a-f]+|\d+)$", insn.op_str)
        if insn.mnemonic in ("movs", "mov.w", "mov") and m:
            regs[insn.dest] = ("imm", int(m.group(1), 0))
    return regs


def _loaded_before(data: bytes, insns: list[Insn], upto: int, reg: str, default, base: int):
    value = default
    for j in insns[:upto]:
        if j.op_str.startswith(reg + ",") and fwlib.literal_address(j) is not None:
            value = ("lit", fwlib.literal(data, j, base))
    return value


def flag_only(data: bytes, dispatcher: Dispatcher, builders: list[tuple[int, int]],
              base: int = fwlib.BASE) -> FlagOnly | None:
    """Check the C1 pattern; None if the dispatcher lacks FE or F0.

    1. the dispatcher prologue holds ``movs rOne,#1`` and literal bases;
    2. FE: ``ldrb t,[frame,#1]; bic rOne,t`` (or ``eor #1``) ``; strb -> [PWR]``;
    3. F0: ``strb`` of constant 1 to PWR (the command turns the light on), and its
       first ``strh`` to a literal base is STATE (brightness);
    4. an A0 builder reads STATE (``ldrb``/``ldrh`` through a register loaded with it).
    """
    address, cases = dispatcher
    if 0xFE not in cases or 0xF0 not in cases:
        return None
    regs = _prologue_regs(data, address, base)
    fe = fwlib.first(data, cases[0xFE].target, 7, base)
    f0 = fwlib.first(data, cases[0xF0].target, 24, base)
    result = FlagOnly(cases[0xFE].target, False)

    one = None
    for k, insn in enumerate(fe):
        if insn.mnemonic in ("bic", "bics", "bic.w"):
            ops = [x.strip() for x in insn.op_str.split(",")]
            one = ops[1] if len(ops) == 3 else ops[0]
        if insn.mnemonic in ("eor", "eor.w") and insn.op_str.endswith("#1"):
            one = "#1"
        if insn.mnemonic.startswith("strb") and one is not None:
            m = re.match(r"(\w+), \[(\w+)\]$", insn.op_str)
            if m:
                pv = _loaded_before(data, fe, k, m.group(2), regs.get(m.group(2)), base)
                onev = ("imm", 1) if one == "#1" else regs.get(one)
                result.flag_only = onev == ("imm", 1) and bool(pv) and pv[0] == "lit"
                result.pwr = pv[1] if pv else None
            break
    if not result.flag_only:
        return result

    for k, insn in enumerate(f0):
        m = re.match(r"(\w+(?:\.\w+)?) (\w+), \[(\w+)(?:, #(0x[0-9a-f]+|\d+))?\]$", insn.text)
        if not m:
            continue
        mnemonic, src, breg, off = m.groups()
        off = int(off, 0) if off else 0
        bv = _loaded_before(data, f0, k, breg, regs.get(breg), base)
        sv = regs.get(src)
        for j in f0[:k]:
            mm = re.match(r"%s, #(0x[0-9a-f]+|\d+)$" % src, j.op_str)
            if j.mnemonic in ("movs", "mov.w", "mov") and mm:
                sv = ("imm", int(mm.group(1), 0))
        if mnemonic.startswith("strb") and bv and bv[0] == "lit" and bv[1] + off == result.pwr and sv == ("imm", 1):
            result.f0_sets_power = True
        if mnemonic.startswith("strh") and result.state is None and bv and bv[0] == "lit":
            result.state = bv[1] + off

    state = result.state
    for builder, value in builders:
        if value != 0xA0 or state is None:
            continue
        before = fwlib.ins_before(data, builder, 60, base)
        bases = [i.dest for i in before if fwlib.literal(data, i, base) == state]
        reads = [i for i in before if re.match(r"ldr[bh](\.w)?$", i.mnemonic)
                 and any(re.search(r"\[%s\]$" % r, i.op_str) for r in bases)]
        if bases and reads:
            result.report, result.report_read = builder, reads[-1].address
            break
        after = fwlib.first(data, builder, 12, base)
        for k, insn in enumerate(after):
            if fwlib.literal(data, insn, base) == state and k + 1 < len(after) and after[k + 1].mnemonic.startswith("ldr"):
                result.report, result.report_read = builder, after[k + 1].address
    return result


# -- one image, analysed -------------------------------------------------------------

@dataclass
class Image:
    path: Path
    data: bytes = field(repr=False)

    @classmethod
    def open(cls, path: Path) -> Image:
        return cls(path, fwlib.load(path))

    @property
    def name(self) -> str:
        return self.path.name

    @cached_property
    def sha256(self) -> str:
        return hashlib.sha256(self.data).hexdigest()

    @cached_property
    def base(self) -> int:
        """Load address, from the vector table (see fwlib.image_base)."""
        return fwlib.image_base(self.data)

    @cached_property
    def insns(self) -> list[Insn]:
        return fwlib.sweep(self.data, self.base)

    @cached_property
    def dispatchers(self) -> list[Dispatcher]:
        return find_dispatchers(self.data, self.insns, base=self.base)

    @cached_property
    def dispatcher(self) -> Dispatcher | None:
        return main_dispatcher(self.dispatchers)

    @cached_property
    def builders(self) -> list[tuple[int, int]]:
        return report_builders(self.insns)

    def handler_fingerprint(self, case: int, n: int) -> str | None:
        if self.dispatcher is None or case not in self.dispatcher[1]:
            return None
        return fingerprint(normalise(self.data, self.dispatcher[1][case].target, n, self.base))

    @cached_property
    def fingerprints(self) -> dict[str, str | None]:
        a0 = [a for a, v in self.builders if v == 0xA0]
        return {
            "FE": self.handler_fingerprint(0xFE, FP_WINDOWS["FE"]),
            "F0": self.handler_fingerprint(0xF0, FP_WINDOWS["F0"]),
            "A0": fingerprint(normalise(self.data, a0[0], FP_WINDOWS["A0"], self.base))
            if a0 and self.dispatcher is not None else None,
        }

    @cached_property
    def flag_only(self) -> FlagOnly | None:
        return flag_only(self.data, self.dispatcher, self.builders, self.base) if self.dispatcher else None


# -- membership ----------------------------------------------------------------------

class Verdict(NamedTuple):
    radio_id: str
    family: str
    method: str
    verdict: str    # agree, disagree, not reproducible, no image
    detail: str


def judge(images: dict[str, dict], evidence: dict[str, Image]) -> list[Verdict]:
    """Check each ``images`` entry of mcu-families.json against what the tool can see.

    * ``identical``: byte-identical to another image the JSON puts in the same family;
    * ``semantic``: the family is C1 and the C1 check passes in full;
    * ``fingerprint``: at least one of the FE, F0 and A0-builder fingerprints equals
      that of a non-identical image in the same family, and none equals that of an
      image in another family;
    * ``traced`` was read instruction by instruction and is not reproduced.
    """
    family = {rid: e["family"] for rid, e in images.items()}
    method = {rid: e["membership"] for rid, e in images.items()}
    out = []
    for rid, entry in images.items():
        fam, how = entry["family"], entry["membership"]

        def v(verdict: str, detail: str) -> Verdict:
            return Verdict(rid, fam, how, verdict, detail)  # noqa: B023

        img = evidence.get(rid)
        if img is None:
            out.append(v("no image", "not in the corpus"))
            continue
        if how == "traced":
            out.append(v("not reproducible", "traced by hand"))
        elif how == "identical":
            twins = [r for r, o in evidence.items() if r != rid and o.sha256 == img.sha256]
            same = [f"{r}({method.get(r)})" for r in twins if family.get(r) == fam]
            other = [f"{r}={family.get(r)}" for r in twins if r in family and family[r] != fam]
            if same and not other:
                out.append(v("agree", "same bytes as " + ", ".join(same)))
            else:
                out.append(v("disagree", f"byte-identical to {twins or 'nothing'}; other families: {other}"))
        elif how == "semantic":
            fo = img.flag_only
            if fam != "C1":
                out.append(v("not reproducible", "the semantic check covers C1 only"))
            elif fo is not None and fo.passes:
                out.append(v("agree", f"PWR={fo.pwr:08x} STATE={fo.state:08x} report {fo.report:x}"))
            else:
                out.append(v("disagree", f"C1 check: {fo}"))
        elif how == "fingerprint":
            mine = img.fingerprints
            same, clash = [], []
            for r, o in evidence.items():
                if r == rid or r not in family or o.sha256 == img.sha256:
                    continue
                hit = [k for k, h in mine.items() if h is not None and o.fingerprints[k] == h]
                if not hit:
                    continue
                label = f"{r}[{','.join(hit)}]({method[r]})"
                (same if family[r] == fam else clash).append(label if family[r] == fam else f"{label}={family[r]}")
            if same and not clash:
                out.append(v("agree", "matches " + " ".join(same)))
            else:
                out.append(v("disagree", f"matches {same or 'nothing'} in family; other families: {clash}"))
        else:
            out.append(v("not reproducible", f"unknown method {how!r}"))
    return out


def flag_only_crosscheck(images: dict[str, dict], evidence: dict[str, Image]) -> list[str]:
    """Images where the FE/F0 part of the C1 check disagrees with the family (C1 or not)."""
    problems = []
    for rid, entry in images.items():
        img = evidence.get(rid)
        fo = img.flag_only if img else None
        if fo is None:
            continue
        c1 = fo.flag_only and fo.f0_sets_power
        if c1 != (entry["family"] == "C1"):
            problems.append(f"{rid} ({entry['family']}): flag-only FE and F0-sets-power is {c1}")
    return problems


def load_evidence(root: Path) -> dict[str, Image]:
    """Every served image in the corpus, keyed by radioId."""
    return {rid: Image.open(p) for p in corpus_images(root) if (rid := radio_id(p))}


# -- command line --------------------------------------------------------------------

def _images(args) -> list[Image]:
    paths = [Path(p) for p in args.images] or corpus_images(args.corpus)
    if not paths:
        raise SystemExit(f"no images under {args.corpus}; see tools/mcu_audit/README.md")
    return [Image.open(p) for p in paths]


def _hex(s: str) -> int:
    return int(s, 16)


def cmd_dispatch(args) -> int:
    for img in _images(args):
        found = ([d for d in img.dispatchers if any(k in d[1] for k in (0xE0, 0xFD, 0xFE))] if args.all
                 else [img.dispatcher] if img.dispatcher else [])
        if not found:
            print(f"{img.name} (no receive dispatcher)")
        for address, cases in found:
            print(img.name, hex(address), " ".join(f"{k:02x}:{cases[k]}" for k in sorted(cases)))
    return 0


def cmd_builders(args) -> int:
    for img in _images(args):
        for address, value in img.builders:
            print(f"{img.name} {address:x} {value:#x}")
    return 0


def cmd_handlers(args) -> int:
    clusters: dict[str, list[str]] = defaultdict(list)
    for img in _images(args):
        h = img.handler_fingerprint(args.case, args.n)
        if h is None or img.dispatcher is None:
            clusters["(none)"].append(img.name)
        else:
            clusters[h].append(f"{img.name}@{img.dispatcher[1][args.case].target:x}")
    for h, members in sorted(clusters.items(), key=lambda kv: -len(kv[1])):
        print(h, len(members), " ".join(members))
    return 0


def cmd_fingerprint(args) -> int:
    for img in _images(args):
        fp = img.fingerprints
        print("%-24s FE=%s F0=%s A0b=%s" % (img.name, *(fp[k] or "-" for k in ("FE", "F0", "A0"))))
    return 0


def cmd_verify(args) -> int:
    for img in _images(args):
        fo = img.flag_only
        if fo is None:
            continue
        if not fo.flag_only:
            print(f"{img.name:<24} FE@{fo.fe:x} FE-not-flag-only")
            continue
        state = f"{fo.state:08x}" if fo.state is not None else None
        rep = f"{fo.report:x}(reads STATE@{fo.report_read:x})" if fo.report is not None else "?"
        pwr = f"{fo.pwr:08x}" if fo.pwr is not None else None
        print(f"{img.name:<24} FE@{fo.fe:x} PWR={pwr} F0->PWR=1:{fo.f0_sets_power} STATE={state} rep={rep}")
    return 0


def cmd_identical(args) -> int:
    groups: dict[str, list[str]] = defaultdict(list)
    for img in _images(args):
        groups[img.sha256].append(img.name)
    for sha, names in sorted(groups.items(), key=lambda kv: kv[1]):
        if len(names) > 1:
            print(sha[:16], " = ".join(names))
    return 0


def cmd_membership(args) -> int:
    doc = json.loads(Path(args.families).read_text())
    evidence = load_evidence(args.corpus)
    if not evidence:
        raise SystemExit(f"no images under {args.corpus}; see tools/mcu_audit/README.md")
    verdicts = judge(doc["images"], evidence)
    for v in verdicts:
        print(f"{v.radio_id} {v.family:<3} {v.method:<11} {v.verdict:<16} {v.detail}")
    cross = flag_only_crosscheck(doc["images"], evidence)
    for line in cross:
        print("cross-check:", line)
    counts = defaultdict(int)
    for v in verdicts:
        counts[v.verdict] += 1
    print("summary:", ", ".join(f"{k} {n}" for k, n in sorted(counts.items())),
          f"; flag-only cross-check {'ok' if not cross else 'FAILED'}")
    return 1 if counts["disagree"] or cross else 0


def cmd_disasm(args) -> int:
    img = Image.open(Path(args.image))
    start = args.address
    if args.case is not None:
        if img.dispatcher is None or args.case not in img.dispatcher[1]:
            raise SystemExit(f"{img.name}: no case {args.case:02x} in the receive dispatcher")
        start = img.dispatcher[1][args.case].target
    if start is None:
        raise SystemExit("give an address or --case")
    print(f"; {img.name} loads at {img.base:#010x}")
    for insn in fwlib.first(img.data, start, args.n, img.base):
        print(fwlib.annotate(img.data, insn, img.base))
    return 0


def cmd_xref(args) -> int:
    img = Image.open(Path(args.image))
    for idx, insn, value in fwlib.literal_xrefs(img.data, img.insns, set(args.targets), img.base):
        ctx = " | ".join(i.text for i in img.insns[idx + 1:idx + 4])
        print(f"{insn.address:08x} {insn.dest} -> {value:08x}   {ctx}")
    return 0


def cmd_access(args) -> int:
    img = Image.open(Path(args.image))
    for a in fwlib.accesses(img.data, img.insns, args.var, args.span, base=img.base):
        if args.writes and a.kind != "W":
            continue
        ctx = " | ".join(i.text for i in a.context)
        print(f"{a.address:08x} {a.kind} {a.insn.text:<28} base={a.base:08x}  <- {ctx}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    parser.add_argument("--corpus", type=Path, default=DEFAULT_CORPUS,
                        help="directory holding mcu_lk8620/, mcu_lk8720/, mcu_lk8728b/ and the loose images")
    sub = parser.add_subparsers(dest="cmd", required=True)

    def corpus_cmd(name: str, fn, help: str) -> argparse.ArgumentParser:
        p = sub.add_parser(name, help=help)
        p.add_argument("images", nargs="*", help="images to check (default: the whole corpus)")
        p.set_defaults(fn=fn)
        return p

    corpus_cmd("dispatch", cmd_dispatch, "the receive dispatcher and its case -> handler map").add_argument(
        "--all", action="store_true", help="every sub-command dispatcher, not just the receive one")
    corpus_cmd("builders", cmd_builders, "A0/A3 report builders")
    p = corpus_cmd("handlers", cmd_handlers, "cluster images by one handler's fingerprint")
    p.add_argument("--case", type=_hex, required=True, help="sub-command, hex (e.g. fe)")
    p.add_argument("-n", type=int, default=24, help="instructions fingerprinted")
    corpus_cmd("fingerprint", cmd_fingerprint, "FE, F0 and A0-builder fingerprints per image")
    corpus_cmd("verify", cmd_verify, "the C1 flag-only-power check per image")
    corpus_cmd("identical", cmd_identical, "groups of byte-identical images")

    p = sub.add_parser("membership", help="check mcu-families.json membership against the corpus")
    p.add_argument("--families", type=Path, default=FAMILIES_JSON)
    p.set_defaults(fn=cmd_membership)

    p = sub.add_parser("disasm", help="annotated disassembly (literal loads resolved)")
    p.add_argument("image")
    p.add_argument("address", type=_hex, nargs="?", help="hex, at the image's own load address")
    p.add_argument("-n", type=int, default=40, help="instructions")
    p.add_argument("--case", type=_hex, help="start at this sub-command's handler instead")
    p.set_defaults(fn=cmd_disasm)

    p = sub.add_parser("xref", help="literal loads of an address")
    p.add_argument("image")
    p.add_argument("targets", type=_hex, nargs="+")
    p.set_defaults(fn=cmd_xref)

    p = sub.add_parser("access", help="loads and stores that touch a RAM variable")
    p.add_argument("image")
    p.add_argument("var", type=_hex)
    p.add_argument("span", type=int, nargs="?", default=1)
    p.add_argument("-w", "--writes", action="store_true", help="stores only")
    p.set_defaults(fn=cmd_access)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
