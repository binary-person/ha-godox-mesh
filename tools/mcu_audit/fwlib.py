"""Shared helpers for the MCU audit.

Load a main-MCU image, disassemble it as Cortex-M Thumb with capstone, resolve
literal-pool loads, and find the code that references or accesses an address.
Most published images load at ``0x08000000``; a few sit behind a bootloader
higher up, and :func:`image_base` finds where from the vector table
(docs/firmware/mcu/README.md, "The corpus"). Every function that turns an address into
a file offset takes that ``base``.
"""

from __future__ import annotations

import re
import struct
from functools import cache
from pathlib import Path
from typing import NamedTuple

import capstone

BASE = 0x08000000
FLASH_END = 0x08100000
#: Vector-table entries read: the initial SP, then handlers (16 system + 47 IRQ).
VECTORS = 64


class Insn(NamedTuple):
    address: int
    size: int
    mnemonic: str
    op_str: str

    @property
    def text(self) -> str:
        return f"{self.mnemonic} {self.op_str}".strip()

    @property
    def dest(self) -> str:
        """The first operand, which is the destination for most instructions."""
        return self.op_str.split(",")[0].strip()


@cache
def _cs() -> capstone.Cs:
    return capstone.Cs(capstone.CS_ARCH_ARM, capstone.CS_MODE_THUMB | capstone.CS_MODE_MCLASS)


def load(path: str | Path) -> bytes:
    return Path(path).read_bytes()


def _is_reset_stub(data: bytes, off: int) -> bool:
    """Keil's reset handler: ``ldr r0,=SystemInit; blx r0; ldr r0,=__main; bx r0``."""
    if not 0 <= off <= len(data) - 8:
        return False
    h = struct.unpack_from("<4H", data, off)
    return h[0] & 0xF800 == 0x4800 and h[1] == 0x4780 and h[2] & 0xF800 == 0x4800 and h[3] == 0x4700


def image_base(data: bytes) -> int:
    """Where an image loads.

    Every published Godox MCU image sits behind a bootloader, so its vectors
    usually *fit* at ``0x08000000`` too; that proves nothing. The base is the
    one, in 4 KB steps, at which the reset vector lands on Keil's reset stub.
    Without a stub (a synthetic image), the image loads at ``0x08000000`` if every
    flash-range vector fits there, else at the reset handler's 64 KB page.

    Entries that are zero or outside flash (``0x08000000..0x080FFFFF``) are ignored.
    Raises ValueError if nothing fits.
    """
    count = min(VECTORS, len(data) // 4)
    entries = struct.unpack_from(f"<{count}I", data, 0)[1:]
    flash = [v & ~1 for v in entries if BASE <= v < FLASH_END]
    if not flash:
        raise ValueError("no flash addresses in the vector table")

    def fits(base: int) -> bool:
        return all(base <= v < base + len(data) for v in flash)

    reset = entries[0] & ~1
    stubs = [b for b in range(BASE, min(reset, BASE + 0x40000) + 1, 0x1000)
             if fits(b) and _is_reset_stub(data, reset - b)]
    if len(stubs) == 1:
        return stubs[0]
    if fits(BASE):
        return BASE
    candidate = entries[0] & 0xFFFF0000
    if fits(candidate):
        return candidate
    raise ValueError(f"vectors {min(flash):#x}..{max(flash):#x} fit neither {BASE:#x} "
                     f"nor {candidate:#x} for a {len(data):#x}-byte image")


def disasm(data: bytes, address: int, nbytes: int, base: int = BASE) -> list[Insn]:
    """Disassemble ``nbytes`` at ``address``, stopping at the first undecodable one."""
    off = address - base
    if off < 0 or off >= len(data):
        return []
    return [Insn(*t) for t in _cs().disasm_lite(data[off:off + nbytes], address)]


def first(data: bytes, address: int, n: int, base: int = BASE) -> list[Insn]:
    """The first ``n`` instructions at ``address``."""
    return disasm(data, address, n * 4, base)[:n]


def sweep(data: bytes, base: int = BASE) -> list[Insn]:
    """Linear sweep of the whole image, restarting two bytes past anything undecodable."""
    out: list[Insn] = []
    off = 0
    while off < len(data):
        got = False
        for t in _cs().disasm_lite(data[off:], base + off):
            insn = Insn(*t)
            out.append(insn)
            got = True
            off = insn.address - base + insn.size
        if not got:
            off += 2
    return out


def word(data: bytes, address: int, base: int = BASE) -> int | None:
    """The little-endian word at ``address``, or None outside the image."""
    off = address - base
    if 0 <= off <= len(data) - 4:
        return struct.unpack_from("<I", data, off)[0]
    return None


def literal_address(insn: Insn) -> int | None:
    """Where a PC-relative ``ldr`` reads its literal from, or None."""
    if insn.mnemonic in ("ldr", "ldr.w") and "[pc, #" in insn.op_str:
        imm = int(insn.op_str.split("[pc, #")[1].rstrip("]"), 16)
        return ((insn.address + 4) & ~3) + imm
    return None


def literal(data: bytes, insn: Insn, base: int = BASE) -> int | None:
    """The value a PC-relative ``ldr`` loads, or None if it is not one."""
    at = literal_address(insn)
    return None if at is None else word(data, at, base)


def ins_before(data: bytes, address: int, n: int = 120, base: int = BASE) -> list[Insn]:
    """The longest straight-line run (up to ``2n`` bytes) that decodes to end exactly at ``address``."""
    for back in range(n * 2, 0, -2):
        run = disasm(data, address - back, back, base)
        if run and run[-1].address + run[-1].size == address and sum(i.size for i in run) == back:
            return run
    return []


def annotate(data: bytes, insn: Insn, base: int = BASE) -> str:
    """One disassembly line with the literal a PC-relative load reads resolved."""
    value = literal(data, insn, base)
    note = f"  ; ={value:08x}" if value is not None else ""
    return f"{insn.address:08x}  {insn.mnemonic:<8} {insn.op_str:<26}{note}"


def literal_xrefs(data: bytes, insns: list[Insn], targets: set[int],
                  base: int = BASE) -> list[tuple[int, Insn, int]]:
    """``(index, insn, value)`` for every literal load of a value in ``targets``."""
    out = []
    for idx, insn in enumerate(insns):
        value = literal(data, insn, base)
        if value is not None and value in targets:
            out.append((idx, insn, value))
    return out


def _width(mnemonic: str) -> int:
    m = mnemonic.split(".")[0]
    if m in ("ldrd", "strd"):
        return 8
    if m.endswith(("b", "sb")) and m.startswith(("ldr", "str")):
        return 1
    if m.endswith(("h", "sh")) and m.startswith(("ldr", "str")):
        return 2
    return 4


class Access(NamedTuple):
    address: int
    kind: str       # "R" or "W"
    insn: Insn
    base: int       # the literal the base register was loaded with
    context: tuple[Insn, ...]


def accesses(data: bytes, insns: list[Insn], var: int, span: int = 1,
             maxback: int = 0x200, window: int = 160, base: int = BASE) -> list[Access]:
    """Loads and stores that touch ``var .. var+span-1`` through a literal base.

    A base register is one loaded from the literal pool with an address ``B``
    where ``var - maxback <= B < var + span``. It is followed forward until it
    is redefined, for at most ``window`` instructions, and never across a call
    or return. Access through a pointer computed any other way is not seen.
    """
    out: dict[tuple[int, str], Access] = {}
    for idx, insn in enumerate(insns):
        reg_base = literal(data, insn, base)
        if reg_base is None or not (var - maxback <= reg_base <= var + span - 1):
            continue
        reg = insn.dest
        pattern = re.compile(r"\[" + re.escape(reg) + r"(?:, #(-?0x[0-9a-f]+|-?\d+))?\]")
        for j in range(idx + 1, min(idx + window, len(insns))):
            k = insns[j]
            m = pattern.search(k.op_str)
            if m and k.mnemonic.startswith(("ldr", "str")) and "!" not in k.op_str:
                at = reg_base + (int(m.group(1), 0) if m.group(1) else 0)
                if at < var + span and at + _width(k.mnemonic) > var:
                    kind = "W" if k.mnemonic.startswith("str") else "R"
                    out[(k.address, kind)] = Access(k.address, kind, k, reg_base, tuple(insns[max(0, j - 4):j]))
            if k.mnemonic in ("bl", "blx", "bx", "pop", "pop.w") or k.mnemonic.startswith("ldm"):
                break
            if k.dest == reg and not k.mnemonic.startswith(("str", "cmp", "cbz", "cbnz", "tst", "push")):
                break
    return [out[k] for k in sorted(out)]
