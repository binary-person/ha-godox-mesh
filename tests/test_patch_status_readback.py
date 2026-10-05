"""The readback patch must leave the 0xFD handler's registers as it found them.

The patch detours the local 0xFD handler to a trampoline that enqueues the
request to the MCU, then replays the handler's first instruction. The enqueue
is a call, so it clobbers r0-r3; if the replayed instruction reads one of those,
the handler continues with garbage. LK8620 and LK8728B keep the request buffer
in r7, which survives the call, but LK8720 keeps it in r2 (``tmov r2, sp``) --
so its trampoline must re-issue that before replaying.
"""

from __future__ import annotations

import struct
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "tools" / "lk8620"))
from patch_status_readback import CHIPS, build, find_dead_sites  # noqa: E402  # ty: ignore[unresolved-import]

BT_BINS = REPO / "nocommit" / "firmware" / "bt-bins"


def _image(chip: str) -> bytes:
    found = sorted(BT_BINS.glob(f"{chip}_MESH_*.bin"))
    if not found:
        pytest.skip("Bluetooth images are local-only (nocommit/ is not committed)")
    return found[0].read_bytes()


def _halfwords(blob: bytes) -> list[int]:
    return [struct.unpack_from("<H", blob, i)[0] for i in range(0, len(blob) - 1, 2)]


@pytest.mark.parametrize("chip", sorted(CHIPS))
def test_the_replayed_instruction_sees_its_base_register(chip: str) -> None:
    stock = _image(chip)
    c = CHIPS[chip]
    displaced = struct.unpack_from("<H", stock, c["fd_detour"])[0]
    assert displaced & 0xF800 == 0x4800, "expected tloadrb rd, [rb, #imm]"
    base = (displaced >> 3) & 7
    patched, info = build(stock, chip)
    site = info["site_readback"]
    trampoline = patched[site : site + 64]
    replay = trampoline.index(stock[c["fd_detour"] : c["fd_detour"] + 4])
    if base >= 4:
        return  # callee-saved: the enqueue call preserves it
    # Something after the enqueue call and before the replay sets it again.
    enqueue_end = c_tjl_end(trampoline, site, c["enqueue"])
    between = _halfwords(trampoline[enqueue_end:replay])
    assert (0x0668 | base) in between, (  # tmov r<base>, sp
        f"{chip}: r{base} is clobbered by the enqueue call and not restored"
    )


def c_tjl_end(trampoline: bytes, site: int, target: int) -> int:
    from patch_status_readback import tjl  # ty: ignore[unresolved-import]

    for off in range(0, len(trampoline) - 3, 2):
        if trampoline[off : off + 4] == tjl(site + off, target):
            return off + 4
    raise AssertionError("no call to the enqueue primitive in the trampoline")


def test_dead_sites_are_found() -> None:
    assert len(find_dead_sites(_image("LK8620"), 2)) == 2
