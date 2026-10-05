"""The Bluetooth-chip document's reproduce table, re-run against the images.

docs/firmware/bt-chip.md ends with a table of commands that reproduce its key
claims. The images are vendor material and never committed, so this runs only
where a local ``nocommit/firmware/`` holds them, and skips otherwise. Where it runs it
checks three kinds of claim mechanically:

* a word read with ``W`` appears in that row's "Look for" column;
* a byte dump read with ``X`` starts with the bytes that column quotes;
* an instruction cited as "`insn` at `0xADDR`" is what disassembles there.
"""

from __future__ import annotations

import re
import struct
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
DOC = REPO / "docs" / "firmware" / "bt-chip.md"
IMAGES = {
    "$I": REPO / "nocommit" / "firmware" / "bt-bins" / "LK8620_MESH_GD_v000066_20250403_beta.bin",
    "LK8720": REPO / "nocommit" / "firmware" / "bt-bins" / "LK8720_MESH_GD_v000066_20250403_beta.bin",
    "LK8728B": REPO / "nocommit" / "firmware" / "bt-bins" / "LK8728B_MESH_GD_v000067_20260603_beta.bin",
}
DISASSEMBLER = REPO / "tools" / "tc32" / "tc32dis.py"

pytestmark = pytest.mark.skipif(
    not all(p.exists() for p in IMAGES.values()) or not DISASSEMBLER.exists(),
    reason="firmware images are local-only (nocommit/ is not committed)",
)


def _rows() -> list[tuple[str, str, str]]:
    appendix = DOC.read_text().split("## Appendix", 1)[1]
    rows = []
    for line in appendix.splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) == 3 and cells[1].startswith("`") and "Command" not in cells[1]:
            rows.append((cells[0], cells[1], cells[2]))
    return rows


def _image(command: str) -> Path:
    if "LK8720" in command:
        return IMAGES["LK8720"]
    if "LK8728B" in command:
        return IMAGES["LK8728B"]
    return IMAGES["$I"]


def _disassemble(image: Path, address: int, length: int) -> dict[int, str]:
    out = subprocess.run(
        [sys.executable, str(DISASSEMBLER), str(image), hex(address), hex(length)],
        capture_output=True, text=True, check=True,
    ).stdout
    lines = {}
    for line in out.splitlines():
        m = re.match(r"\s*([0-9a-f]{6})\s+[0-9a-f]+\s+(.*)", line)
        if m:
            lines[int(m.group(1), 16)] = re.sub(r"\s+", "", m.group(2).split(";")[0])
    return lines


ROWS = _rows()


def test_the_table_was_found() -> None:
    assert len(ROWS) >= 20


@pytest.mark.parametrize("claim,command,look_for", ROWS, ids=[r[0] for r in ROWS])
def test_reproduce_row(claim: str, command: str, look_for: str) -> None:
    problems = []
    image = _image(command)
    data = image.read_bytes()
    for addr in re.findall(r"W \S+ (0x[0-9a-f]+)", command):
        word = struct.unpack_from("<I", data, int(addr, 16))[0]
        if not re.search(rf"\b0x0*{word:x}\b", claim + " " + look_for):
            problems.append(f"W {addr} reads {word:#x}, which the row does not mention")
    for addr, length in re.findall(r"X \S+ (0x[0-9a-f]+) (\w+)", command):
        dump = data[int(addr, 16):int(addr, 16) + int(length, 0)].hex(" ")
        quoted = [q for q in re.findall(r"`((?:[0-9a-f]{2} )+[0-9a-f]{2})`", look_for)]
        if quoted and not any(dump.startswith(q) or q.startswith(dump) for q in quoted):
            problems.append(f"X {addr} {length} reads {dump!r}, not {quoted}")
    ranges = [(int(a, 16), int(n, 16)) for a, n in re.findall(r"D \S+ (0x[0-9a-f]+) (0x[0-9a-f]+)", command)]
    listing: dict[int, str] = {}
    for start, length in ranges:
        listing.update(_disassemble(image, start, length))
    for insn, addr in re.findall(r"`([a-z][^`]*?)` at `(0x[0-9a-f]+)`", look_for):
        at = int(addr, 16)
        if at not in listing:
            continue  # outside the ranges this row disassembles
        if re.sub(r"\s+", "", insn) not in listing[at]:
            problems.append(f"{addr}: expected `{insn}`, found `{listing[at]}`")
    assert not problems, f"{claim}:\n" + "\n".join(problems)
