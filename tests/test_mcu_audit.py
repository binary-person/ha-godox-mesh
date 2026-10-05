"""The MCU audit tool (tools/mcu_audit/).

The pure parts -- literal resolution, fingerprint normalisation, dispatcher and
builder detection, the membership rules -- run on hand-assembled Thumb bytes, so
they run everywhere. The corpus tests re-run the audit against the images and
check it against docs/firmware/mcu-families.json and docs/firmware/mcu/README.md; the
images are vendor material and never committed, so those run only where a local
``nocommit/firmware/`` holds them.
"""

from __future__ import annotations

import json
import re
import struct
import sys
from pathlib import Path

import pytest

pytest.importorskip("capstone")

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "tools" / "mcu_audit"))

import audit  # noqa: E402  # ty: ignore[unresolved-import]
import fwlib  # noqa: E402  # ty: ignore[unresolved-import]

BASE = fwlib.BASE


def thumb(*halfwords: int) -> bytes:
    return b"".join(struct.pack("<H", h) for h in halfwords)


def bl(at: int, target: int) -> tuple[int, int]:
    """The two halfwords of a Thumb-2 ``bl`` at ``at`` to ``target``."""
    off = (target - (at + 4)) >> 1
    s = (off >> 23) & 1
    i1, i2 = (off >> 22) & 1, (off >> 21) & 1
    j1, j2 = (1 - i1) ^ s, (1 - i2) ^ s
    return 0xF000 | (s << 10) | ((off >> 11) & 0x3FF), 0xD000 | (j1 << 13) | (j2 << 11) | (off & 0x7FF)


def image_at(offset: int, code: bytes, size: int = 0x100) -> bytes:
    data = bytearray(size)
    data[offset:offset + len(code)] = code
    return bytes(data)


# -- fwlib -----------------------------------------------------------------------------

def test_literal_loads_are_resolved() -> None:
    # 0x00: ldr r0, [pc, #4] ; bx lr ; nop ; nop ; .word 0x20000064
    data = thumb(0x4801, 0x4770, 0xBF00, 0xBF00) + struct.pack("<I", 0x20000064)
    insn = fwlib.first(data, BASE, 1)[0]
    assert fwlib.literal_address(insn) == BASE + 8
    assert fwlib.literal(data, insn) == 0x20000064
    assert "=20000064" in fwlib.annotate(data, insn)


def test_sweep_restarts_past_undecodable_bytes() -> None:
    # movs r0,#1 ; <undefined 32-bit encoding> ; movs r1,#2
    data = thumb(0x2001, 0xFFFF, 0xFFFF, 0x2102)
    texts = [i.text for i in fwlib.sweep(data)]
    assert texts[0] == "movs r0, #1"
    assert texts[-1] == "movs r1, #2"


def test_ins_before_ends_exactly_at_the_address() -> None:
    data = thumb(0x2001, 0x2102, 0x2203, 0x4770)
    run = fwlib.ins_before(data, BASE + 6, 3)
    assert [i.text for i in run] == ["movs r0, #1", "movs r1, #2", "movs r2, #3"]


def test_accesses_follow_a_literal_base_until_it_is_redefined() -> None:
    # ldr r1,=0x20000060 ; strb r0,[r1,#4] ; ldrh r2,[r1,#4] ; movs r1,#0 ; strb r0,[r1,#4] ; bx lr
    code = thumb(0x4902, 0x7108, 0x888A, 0x2100, 0x7108, 0x4770) + struct.pack("<I", 0x20000060)
    insns = fwlib.sweep(code)
    found = fwlib.accesses(code, insns, 0x20000064)
    assert [(a.address - BASE, a.kind) for a in found] == [(2, "W"), (4, "R")]
    assert fwlib.literal_xrefs(code, insns, {0x20000060})[0][1].address == BASE


# -- load address -----------------------------------------------------------------------

def vectors(*entries: int, size: int = 0x400) -> bytes:
    """A vector table (initial SP, then handlers) padded to ``size`` bytes."""
    return image_at(0, struct.pack(f"<{len(entries)}I", *entries), size)


def test_an_image_whose_vectors_fit_loads_at_0x08000000() -> None:
    data = vectors(0x20004000, BASE + 0x101, 0, BASE + 0x201, 0xFFFFFFFF, BASE + 0x3FF)
    assert fwlib.image_base(data) == BASE


def test_an_image_behind_a_bootloader_loads_at_its_reset_handlers_64k_page() -> None:
    data = vectors(0x20004000, 0x08010101, 0x08010201, 0x080103F1)
    assert fwlib.image_base(data) == 0x08010000


def _stub_image(base: int, reset_off: int, size: int = 0x2000) -> bytes:
    """Vectors pointing at ``base + reset_off``, where a Keil reset stub sits:
    ldr r0,=SystemInit; blx r0; ldr r0,=__main; bx r0."""
    data = bytearray(vectors(0x20004000, base + reset_off + 1, base + 0x301, size=size))
    data[reset_off:reset_off + 8] = struct.pack("<4H", 0x4809, 0x4780, 0x4809, 0x4700)
    return bytes(data)


def test_the_base_is_where_the_reset_vector_lands_on_the_reset_stub() -> None:
    """The vectors of an image behind a 32 KB bootloader also *fit* at
    0x08000000; only the reset stub says where it really is."""
    assert fwlib.image_base(_stub_image(0x08008000, 0x400)) == 0x08008000
    assert fwlib.image_base(_stub_image(0x08007000, 0x1C4)) == 0x08007000


def test_a_base_that_still_does_not_fit_is_an_error() -> None:
    data = vectors(0x20004000, 0x08010101, 0x08020001)
    with pytest.raises(ValueError):
        fwlib.image_base(data)


def test_reads_use_the_base_they_are_given() -> None:
    data = thumb(0x4801, 0x4770, 0xBF00, 0xBF00) + struct.pack("<I", 0x20000064)
    insn = fwlib.first(data, 0x08010000, 1, base=0x08010000)[0]
    assert insn.address == 0x08010000
    assert fwlib.literal(data, insn, base=0x08010000) == 0x20000064
    assert fwlib.word(data, 0x08010008, base=0x08010000) == 0x20000064
    assert fwlib.word(data, 0x08010008) is None


# -- fingerprints ---------------------------------------------------------------------

def _handler(at: int, literal: int, callee: int, imm: int = 1) -> bytes:
    """movs r0,#imm ; ldr r1,[pc,#4] ; bl callee ; b . ; nop ; .word literal"""
    return (thumb(0x2000 | imm, 0x4901) + thumb(*bl(at + 4, callee))
            + thumb(0xE7FE, 0xBF00) + struct.pack("<I", literal))


def test_fingerprint_masks_literals_calls_and_absolute_branch_targets() -> None:
    a = image_at(0x10, _handler(BASE + 0x10, 0x20000064, BASE + 0x80))
    b = image_at(0x40, _handler(BASE + 0x40, 0x20000999, BASE + 0xC0))
    na = audit.normalise(a, BASE + 0x10, 5)
    nb = audit.normalise(b, BASE + 0x40, 5)
    assert na == ["movs r0, #1", "ldr r1,LIT", "bl FN", "b #+0", "nop "]
    assert audit.fingerprint(na) == audit.fingerprint(nb)


def test_fingerprint_changes_when_the_code_does() -> None:
    a = image_at(0x10, _handler(BASE + 0x10, 0x20000064, BASE + 0x80, imm=1))
    b = image_at(0x10, _handler(BASE + 0x10, 0x20000064, BASE + 0x80, imm=2))
    assert audit.fingerprint(audit.normalise(a, BASE + 0x10, 5)) != audit.fingerprint(
        audit.normalise(b, BASE + 0x10, 5))


# -- dispatchers and builders ------------------------------------------------------------

def test_a_cmp_chain_is_found_and_its_cases_resolved() -> None:
    # 0x00 cmp r0,#0xf0 ; 0x02 beq 0x20 ; 0x04 cmp r0,#0xfe ; 0x06 beq 0x30
    # 0x08 cmp r0,#0xe0 ; 0x0a bne 0x40 (falls through to 0x0c) ; 0x0c bx lr
    code = thumb(0x28F0, 0xD00D, 0x28FE, 0xD013, 0x28E0, 0xD119, 0x4770)
    data = image_at(0, code)
    dispatchers = audit.find_dispatchers(data, fwlib.sweep(data))
    assert len(dispatchers) == 1
    address, cases = dispatchers[0]
    assert address == BASE
    assert cases[0xF0] == audit.Case(BASE + 0x20)
    assert cases[0xFE] == audit.Case(BASE + 0x30)
    assert cases[0xE0] == audit.Case(BASE + 0x0C, "ft")
    assert audit.main_dispatcher(dispatchers) == dispatchers[0]


def test_the_bluetooth_reply_dispatcher_is_not_the_receive_one() -> None:
    reply = (BASE, {0xE0: audit.Case(1), 0xE1: audit.Case(2), 0xF0: audit.Case(3)})
    receive = (BASE + 0x100, {0xE0: audit.Case(1), 0xF0: audit.Case(3), 0xFE: audit.Case(4)})
    assert audit.main_dispatcher([reply, receive]) == receive
    assert audit.main_dispatcher([reply]) is None


def test_report_builders_are_a0_or_a3_stored_as_a_byte() -> None:
    # movs r0,#0xa0 ; strb r0,[r1] ; movs r2,#0xa3 ; nop ; strb r2,[r1,#1] ; movs r3,#0xa0 ; bx lr
    code = thumb(0x20A0, 0x7008, 0x22A3, 0xBF00, 0x704A, 0x23A0, 0x4770)
    assert audit.report_builders(fwlib.sweep(code)) == [(BASE, 0xA0), (BASE + 4, 0xA3)]


# -- membership rules -------------------------------------------------------------------

class FakeImage:
    def __init__(self, sha: str, fe=None, f0=None, a0=None, flag_only=None) -> None:
        self.sha256 = sha
        self.fingerprints = {"FE": fe, "F0": f0, "A0": a0}
        self.flag_only = flag_only


def _entries(**kw: tuple[str, str]) -> dict[str, dict]:
    return {rid: {"family": fam, "membership": how} for rid, (fam, how) in kw.items()}


def _verdicts(images, evidence) -> dict[str, str]:
    return {v.radio_id: v.verdict for v in audit.judge(images, evidence)}


def test_identical_needs_a_byte_identical_image_in_the_same_family() -> None:
    images = _entries(A=("C1", "traced"), B=("C1", "identical"), C=("C2", "identical"))
    evidence = {"A": FakeImage("x"), "B": FakeImage("x"), "C": FakeImage("y")}
    assert _verdicts(images, evidence) == {"A": "not reproducible", "B": "agree", "C": "disagree"}


def test_fingerprint_needs_a_match_in_family_and_none_outside_it() -> None:
    images = _entries(A=("C1", "traced"), B=("C1", "fingerprint"), C=("C2", "traced"),
                      D=("C1", "fingerprint"), E=("C1", "fingerprint"))
    evidence = {
        "A": FakeImage("a", fe="1", f0="2", a0="3"),
        "B": FakeImage("b", fe="1", f0="9", a0="8"),   # FE matches A
        "C": FakeImage("c", fe="7", f0="6", a0="5"),
        "D": FakeImage("d", fe="7", f0="2", a0="4"),   # F0 matches A but FE matches C2
        "E": FakeImage("e", fe="0"),                   # matches nothing
    }
    v = _verdicts(images, evidence)
    assert (v["B"], v["D"], v["E"]) == ("agree", "disagree", "disagree")


def test_fingerprint_does_not_count_a_byte_identical_copy() -> None:
    images = _entries(A=("C1", "fingerprint"), B=("C1", "identical"))
    evidence = {"A": FakeImage("x", fe="1"), "B": FakeImage("x", fe="1")}
    assert _verdicts(images, evidence)["A"] == "disagree"


def test_semantic_is_the_full_c1_check() -> None:
    ok = audit.FlagOnly(fe=BASE, flag_only=True, pwr=1, f0_sets_power=True, state=2, report=3, report_read=4)
    no_report = audit.FlagOnly(fe=BASE, flag_only=True, pwr=1, f0_sets_power=True, state=2)
    images = _entries(A=("C1", "semantic"), B=("C1", "semantic"), C=("C2", "semantic"), D=("C1", "semantic"))
    evidence = {"A": FakeImage("a", flag_only=ok), "B": FakeImage("b", flag_only=no_report),
                "C": FakeImage("c", flag_only=ok)}
    assert _verdicts(images, evidence) == {
        "A": "agree", "B": "disagree", "C": "not reproducible", "D": "no image"}


def test_the_crosscheck_flags_a_non_c1_image_with_flag_only_power() -> None:
    fo = audit.FlagOnly(fe=BASE, flag_only=True, pwr=1, f0_sets_power=True)
    images = _entries(A=("C1", "traced"), B=("C2", "traced"))
    evidence = {"A": FakeImage("a", flag_only=fo), "B": FakeImage("b", flag_only=fo)}
    assert audit.flag_only_crosscheck(images, evidence) == [
        "B (C2): flag-only FE and F0-sets-power is True"]


def test_radio_id_is_the_file_name_prefix() -> None:
    assert audit.radio_id(Path("00AD_LE300Bi.bin")) == "00AD"
    assert audit.radio_id(Path("ML80BiV105.bin")) is None


def test_the_cli_parses_every_subcommand() -> None:
    parser = audit.build_parser()
    for argv in (["dispatch"], ["dispatch", "--all", "x.bin"], ["builders"], ["handlers", "--case", "fe"],
                 ["fingerprint"], ["verify"], ["identical"], ["membership"],
                 ["disasm", "x.bin", "8000c40"], ["disasm", "x.bin", "--case", "f0"],
                 ["xref", "x.bin", "20000064"], ["access", "x.bin", "20000064", "2", "-w"]):
        assert callable(parser.parse_args(argv).fn)


# -- against the corpus -----------------------------------------------------------------

CORPUS = audit.DEFAULT_CORPUS
FAMILIES = json.loads((REPO / "docs" / "firmware" / "mcu-families.json").read_text())
MCU_DOC = REPO / "docs" / "firmware" / "mcu/README.md"
local_corpus = pytest.mark.skipif(
    not all((CORPUS / d).is_dir() for d in audit.SERVED_DIRS),
    reason="firmware images are local-only (nocommit/ is not committed)",
)


@pytest.fixture(scope="module")
def evidence() -> dict[str, audit.Image]:
    return audit.load_evidence(CORPUS)


@local_corpus
def test_membership_agrees_with_mcu_families_json(evidence) -> None:
    verdicts = audit.judge(FAMILIES["images"], evidence)
    wrong = [v for v in verdicts if v.verdict in ("disagree", "no image")]
    assert not wrong, "\n".join(map(str, wrong))
    reproduced = {v.method for v in verdicts if v.verdict == "agree"}
    assert reproduced == {"identical", "semantic", "fingerprint"}


@local_corpus
def test_flag_only_power_separates_c1_from_every_other_family(evidence) -> None:
    assert audit.flag_only_crosscheck(FAMILIES["images"], evidence) == []


@local_corpus
def test_the_byte_identical_groups_are_the_ones_mcu_md_lists() -> None:
    text = MCU_DOC.read_text()
    m = re.search(r"Several are byte-identical: (.*?)\.\n", text, re.S)
    assert m, "mcu/README.md no longer lists the byte-identical images"
    listed = m.group(1)
    doc_groups = {frozenset(n.strip() for n in group.split("=")) for group in listed.replace("\n", " ").split(";")}

    def label(path: Path) -> str:
        return path.stem.split("_", 1)[1] if audit.radio_id(path) else path.stem

    by_sha: dict[str, set[str]] = {}
    for path in audit.corpus_images(CORPUS):
        by_sha.setdefault(audit.Image.open(path).sha256, set()).add(label(path))
    found = {frozenset(g) for g in by_sha.values() if len(g) > 1}
    assert found == doc_groups


@local_corpus
def test_tp2r_loads_behind_a_64k_bootloader() -> None:
    img = audit.Image.open(CORPUS / "mcu_lk8620" / "002A_TP2R.bin")
    assert img.base == 0x08010000
    word = fwlib.word(img.data, 0x08037A44, base=img.base)
    assert word is not None and struct.pack("<I", word)[:3] == b"02\x00"
    assert audit.Image.open(CORPUS / "mcu_lk8720" / "00AD_LE300Bi.bin").base == 0x08008000


LOAD_BASES = {
    "0x08010000": ["002A", "002B", "0045", "0058", "0059", "005A"],
    "0x0800c000": ["0073", "007A", "007B", "007C", "007D", "007E", "007F", "0088", "008C",
                   "00A0", "00B5", "00B6", "00BB", "00C2", "00C8"],
    "0x08008000": ["0074", "0075", "0079", "0085", "0094", "0095", "00AD", "00AE", "00AF",
                   "00B8", "00BD", "00BE", "00BF", "00C5", "00C6", "00CF"],
    "0x08009000": ["00CC", "00CD"],
    "0x08005000": ["008F"],
    "0x08004000": ["0097", "EC7B", "0078", "0084", "008A", "008B", "0090", "00A4", "00A5",
                   "00A8", "00B3", "00B4", "00D2", "0089", "00A1", "00A6", "00A7", "00A9",
                   "00C4"],
}


@local_corpus
def test_every_image_has_its_reset_stub_at_its_base() -> None:
    """No published MCU image loads at 0x08000000; each sits behind a bootloader."""
    want = {rid: int(base, 16) for base, rids in LOAD_BASES.items() for rid in rids}
    got = {}
    for path in sorted(CORPUS.glob("mcu_*/*.bin")):
        got[audit.radio_id(path)] = audit.Image.open(path).base
    assert {r: hex(b) for r, b in got.items()} == {r: hex(b) for r, b in want.items()}
    assert audit.Image.open(CORPUS / "ul150.bin").base == 0x08007000
