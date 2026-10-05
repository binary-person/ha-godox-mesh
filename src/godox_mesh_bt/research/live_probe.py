"""Instrumented experiments against a real light.

Every result in ``docs/live/`` comes from one of the experiments here. Each
opens one proxy connection, logs every inbound access message with a timestamp
and sequence number, and prints what it sent and what came back, so a run's
output is the evidence itself.

Run one with::

    uv run python -m godox_mesh_bt.research.live_probe <experiment> \\
        --device <address> --state mesh_state.json [--log run.log]

``--list`` names the experiments. Several change the light's state (power,
effects, brightness); none sends a frame outside the documented command set.

This reaches into :class:`~godox_mesh_bt.controller.GodoxController` internals
(the inbound PDU hook and raw proxy writes) on purpose: a research harness has
to see traffic the controller would otherwise discard.

Examples
--------
>>> split_opcode(bytes([0x82, 0x04, 0x01]))
(33284, b'\\x01')
>>> classify_status(bytes.fromhex("a0282d32ffff0160"))
'report'
"""

from __future__ import annotations

import argparse
import asyncio
import time
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import TextIO

from godox_mesh_bt.controller import RESPONSE_OPCODE, GodoxController
from godox_mesh_bt.crypto import (
    aes_ccm_decrypt,
    decrypt_network_pdu,
    decrypt_proxy_network_pdu,
    deobfuscate,
    k2,
    pack_proxy_network_pdu,
)
from godox_mesh_bt.protocol import (
    RECORD_CURRENT,
    SUB_STATUS_CCT,
    SUB_STATUS_EFFECT,
    build_cct_command,
    build_color_chip_command,
    build_effect_command,
    build_status_request,
    build_v2_command,
)

#: The status request's end byte that returns the MCU's most recent frame.
RECORD_LAST_FRAME = RECORD_CURRENT

POWER_ON = build_v2_command(0xFE, 0xFF, bytes([0x00]))
POWER_OFF = build_v2_command(0xFE, 0xFF, bytes([0x01]))


def split_opcode(access_payload: bytes) -> tuple[int, bytes]:
    """Split an access payload into its opcode and parameters.

    SIG opcodes are one or two bytes, big-endian; vendor opcodes are three,
    and this library writes them little-endian, as the light does.

    Examples
    --------
    >>> hex(split_opcode(bytes([0xF1, 0x11, 0x02, 0xA0]))[0])
    '0x211f1'
    """
    first = access_payload[0]
    if first < 0x80:
        return first, access_payload[1:]
    if first < 0xC0:
        return int.from_bytes(access_payload[:2], "big"), access_payload[2:]
    return int.from_bytes(access_payload[:3], "little"), access_payload[3:]


def classify_status(frame: bytes) -> str:
    """Say whether a status frame is the MCU's report or its echo of a command.

    The MCU writes ``ff ff`` into bytes 4-5 and a non-``ff`` byte 6 when it
    reports its own state. Its echo of a received command keeps that command's
    tail instead: curve, tint and tenths for colour temperature, ``ff`` padding
    for an effect. This holds for frames this library sends; a command whose
    own tail happened to read ``ff ff xx`` would be misread.

    Examples
    --------
    >>> classify_status(bytes.fromhex("a3250200ffffff87"))
    'echo'
    """
    if len(frame) < 7 or frame[0] not in (SUB_STATUS_CCT, SUB_STATUS_EFFECT):
        raise ValueError(f"not an A0/A3 status frame: {frame.hex()}")
    if frame[4] == 0xFF and frame[5] == 0xFF and frame[6] != 0xFF:
        return "report"
    return "echo"


def parse_segment(lower_pdu: bytes) -> tuple[int, int, int, int, bytes] | None:
    """Read a segmented lower-transport access PDU's header.

    Returns ``(szmic, seq_zero, seg_o, seg_n, data)``, or ``None`` when the PDU
    is not segmented. Messages longer than one network PDU -- status records
    over 8 bytes, for instance -- arrive this way, and the controller does not
    reassemble them.

    Examples
    --------
    >>> parse_segment(bytes([0x80, 0x00, 0x04, 0x01]) + b"xy")
    (0, 1, 0, 1, b'xy')
    >>> parse_segment(bytes([0x00, 0x01])) is None
    True
    """
    if not lower_pdu or not lower_pdu[0] & 0x80:
        return None
    header = int.from_bytes(lower_pdu[1:4], "big")
    return (header >> 23, (header >> 10) & 0x1FFF, (header >> 5) & 0x1F,
            header & 0x1F, lower_pdu[4:])


def seq_auth(seq: int, seq_zero: int) -> int:
    """The sequence number a segmented message's nonce uses.

    Examples
    --------
    >>> seq_auth(0x2003, 0x0001)
    8193
    """
    return seq - ((seq - seq_zero) & 0x1FFF)


class Probe:
    """One live connection, with every inbound access message recorded.

    Parameters
    ----------
    controller
        A connected controller.
    log
        Optional file that receives every line printed.
    """

    def __init__(self, controller: GodoxController, log: TextIO | None = None) -> None:
        self.controller = controller
        self.dst = controller.state.node_address
        self.rx: list[tuple[float, int, int, int, bytes]] = []
        self._log_file = log
        self._t0 = time.monotonic()
        self._arrived = asyncio.Event()
        self._segments: dict[tuple[int, int], dict[int, bytes]] = {}
        original = controller._handle_response

        def hook(pdu: bytes) -> None:
            self._record(pdu)
            original(pdu)

        setattr(controller, "_handle_response", hook)

    def _record(self, pdu: bytes) -> None:
        state = self.controller.state
        try:
            decrypted = decrypt_proxy_network_pdu(
                pdu,
                bytes.fromhex(state.network_key),
                bytes.fromhex(state.app_key),
                iv_index=state.iv_index,
            )
        except Exception:  # noqa: BLE001 - beacons, foreign traffic, segments
            self._record_segment(pdu)
            return
        if not decrypted.access_payload:
            return
        opcode, params = split_opcode(decrypted.access_payload)
        self.rx.append((self.now(), decrypted.src, decrypted.seq, opcode, params))
        self.log(
            "RX",
            f"src={decrypted.src:04x} dst={decrypted.dst:04x} seq={decrypted.seq} "
            f"op={opcode:06x} {params.hex()}",
        )
        self._arrived.set()

    def _record_segment(self, pdu: bytes) -> None:
        """Collect a segment; when the message is complete, record it."""
        if not pdu or pdu[0] != 0x00:
            return
        state = self.controller.state
        _, enc_key, priv_key = k2(bytes.fromhex(state.network_key))
        try:
            deobf = deobfuscate(pdu[1:], priv_key, state.iv_index)
            dst, lower = decrypt_network_pdu(deobf, enc_key, state.iv_index)
        except Exception:  # noqa: BLE001 - not ours
            return
        segment = parse_segment(lower)
        if segment is None:
            return
        szmic, seq_zero, seg_o, seg_n, data = segment
        seq = int.from_bytes(deobf[2:5], "big")
        src = int.from_bytes(deobf[5:7], "big")
        parts = self._segments.setdefault((src, seq_zero), {})
        repeat = seg_o in parts
        parts[seg_o] = data
        self.log("SEG", f"src={src:04x} seq={seq} seq_zero={seq_zero} "
                        f"segment {seg_o}/{seg_n}{' (repeat)' if repeat else ''}")
        if -1 in parts or len(parts) != seg_n + 1:
            return  # already reported, or still incomplete
        upper = b"".join(parts[i] for i in range(seg_n + 1))
        nonce = (bytes([0x01, szmic << 7]) + seq_auth(seq, seq_zero).to_bytes(3, "big")
                 + src.to_bytes(2, "big") + dst.to_bytes(2, "big")
                 + state.iv_index.to_bytes(4, "big"))
        try:
            access = aes_ccm_decrypt(bytes.fromhex(state.app_key), nonce, upper, 8 if szmic else 4)
        except Exception as err:  # noqa: BLE001
            self.log("SEG", f"reassembled message did not decrypt: {err}")
            return
        parts[-1] = b"done"
        opcode, params = split_opcode(access)
        self.rx.append((self.now(), src, seq, opcode, params))
        self.log("RX", f"src={src:04x} dst={dst:04x} seq={seq} op={opcode:06x} {params.hex()} (segmented)")
        self._arrived.set()

    def now(self) -> float:
        """Seconds since the probe started."""
        return time.monotonic() - self._t0

    def log(self, kind: str, message: str) -> None:
        """Print one timestamped line, and copy it to the log file."""
        line = f"{self.now():8.3f} {kind:6s} {message}"
        print(line, flush=True)
        if self._log_file is not None:
            self._log_file.write(line + "\n")
            self._log_file.flush()

    async def send(self, frame: bytes, note: str = "") -> None:
        """Send a complete Godox frame on the vendor opcode."""
        self.log("TX", f"{frame.hex()} {note}")
        await self.controller.send_payload(frame, dst=self.dst)

    async def send_access(self, access_payload: bytes, note: str = "") -> None:
        """Send a raw access payload, such as a SIG model message."""
        self.log("TX", f"access {access_payload.hex()} {note}")
        c = self.controller
        pdu = pack_proxy_network_pdu(
            access_payload,
            bytes.fromhex(c.state.network_key),
            bytes.fromhex(c.state.app_key),
            iv_index=c.state.iv_index,
            seq=c.state.sequence_number,
            src=c.state.provisioner_address,
            dst=self.dst,
            ttl=10,
        )
        await c._client.write_proxy(pdu)
        c._advance_state()

    async def wait_for(
        self,
        match: Callable[[tuple[float, int, int, int, bytes]], bool],
        after: int,
        timeout: float,
    ) -> tuple[float, int, int, int, bytes] | None:
        """Return the first message at index ``after`` or later that matches."""
        deadline = time.monotonic() + timeout
        while True:
            for event in self.rx[after:]:
                if match(event):
                    return event
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return None
            self._arrived.clear()
            try:
                await asyncio.wait_for(self._arrived.wait(), remaining)
            except (TimeoutError, asyncio.TimeoutError):
                pass

    async def query(self, record: int = SUB_STATUS_CCT, data_byte: int = 1,
                    timeout: float = 3.0) -> bytes | None:
        """Ask for one status record and return the first reply to arrive."""
        start = len(self.rx)
        await self.send(build_status_request(data_byte=data_byte, record=record),
                        f"query {data_byte:02x}/{record:02x}")
        event = await self.wait_for(lambda e: e[3] == RESPONSE_OPCODE, start, timeout)
        return event[4] if event else None

    async def brightness_after(self, frame: bytes, settle: float = 0.6) -> int | None:
        """Send a command, wait for the MCU's report, return A0's brightness."""
        await self.send(frame)
        await asyncio.sleep(settle)
        reply = await self.query(SUB_STATUS_CCT)
        return reply[1] if reply else None


# -- experiments -------------------------------------------------------------

Experiment = Callable[[Probe], Awaitable[None]]
EXPERIMENTS: dict[str, Experiment] = {}


def experiment(fn: Experiment) -> Experiment:
    """Register an experiment under its function name."""
    EXPERIMENTS[getattr(fn, "__name__").replace("_", "-")] = fn
    return fn


@experiment
async def echo_timing(p: Probe) -> None:
    """Poll A0 at increasing delays after a command: echo, then report."""
    for brightness, kelvin in ((40, 4500), (70, 3300)):
        await p.send(build_cct_command(brightness, kelvin), f"set {brightness}/{kelvin}")
        for delay in (0.05, 0.15, 0.3, 0.6, 1.0, 2.0, 4.0):
            reply = await p.query()
            if reply:
                p.log("RESULT", f"~{delay}s {reply.hex()} {classify_status(reply)}")
            await asyncio.sleep(delay)


@experiment
async def records(p: Probe) -> None:
    """Every record A0-AF, the last-frame record, and FD 02/03."""
    for record in [*range(0xA0, 0xB0), RECORD_LAST_FRAME]:
        reply = await p.query(record, timeout=1.5)
        p.log("RESULT", f"record {record:02x}: {reply.hex() if reply else 'no reply'}")
    for data_byte in (2, 3):
        reply = await p.query(SUB_STATUS_CCT, data_byte=data_byte, timeout=1.5)
        p.log("RESULT", f"FD {data_byte:02x}: {reply.hex() if reply else 'no reply'}")


async def _mode_snapshot(p: Probe, tag: str) -> None:
    last = await p.query(RECORD_LAST_FRAME)
    a0 = await p.query(SUB_STATUS_CCT)
    a3 = await p.query(SUB_STATUS_EFFECT)
    p.log("RESULT", f"{tag}: 03={last and last.hex()} A0={a0 and a0.hex()} A3={a3 and a3.hex()}")


@experiment
async def mode(p: Probe) -> None:
    """Which record reflects the current mode across CCT, effects and power."""
    steps: list[tuple[str, bytes]] = [
        ("cct 33/3300", build_cct_command(33, 3300)),
        ("effect 5 at 44", build_effect_command(5, 44, 0)),
        ("power off", POWER_OFF),
        ("power on", POWER_ON),
        ("cct 66/6000", build_cct_command(66, 6000)),
        ("same cct again", build_cct_command(66, 6000)),
        ("invalid effect 12", build_effect_command(12, 44, 0)),
        ("cct 50/4000", build_cct_command(50, 4000)),
    ]
    await _mode_snapshot(p, "start")
    for tag, frame in steps:
        await p.send(frame, tag)
        await asyncio.sleep(0.8)
        await _mode_snapshot(p, f"after {tag}")


@experiment
async def effects(p: Probe) -> None:
    """Symbols 0-20 from CCT mode: which the MCU accepts, and what it reports."""
    for symbol in range(21):
        await p.send(build_cct_command(50, 4000), "reset to cct")
        await asyncio.sleep(0.5)
        await p.send(build_effect_command(symbol, 37, 0), f"effect {symbol}")
        await asyncio.sleep(0.6)
        reply = await p.query(SUB_STATUS_EFFECT)
        if reply:
            p.log("RESULT", f"symbol {symbol}: {reply.hex()} {classify_status(reply)} "
                            f"-> effect {reply[2]} gear {reply[3]}")


@experiment
async def speed_table(p: Probe) -> None:
    """How (symbol, speed) resolves, including speeds past an effect's gears."""
    cases = [(1, s) for s in (*range(13), 20)] + [(3, s) for s in range(3, 9)] + [
        (5, 1), (4, 1), (8, 1), (8, 5)]
    for symbol, speed in cases:
        await p.send(build_cct_command(50, 4000), "reset")
        await asyncio.sleep(0.7)
        await p.send(build_effect_command(symbol, 50, speed), f"effect {symbol} speed {speed}")
        await asyncio.sleep(1.0)
        reply = await p.query(RECORD_LAST_FRAME)
        if reply:
            p.log("RESULT", f"sent {symbol}/{speed} -> effect {reply[2]} gear {reply[3]} "
                            f"({classify_status(reply)})")


@experiment
async def limits(p: Probe) -> None:
    """Clamping, tenths, bursts, and a poll racing a command."""
    for label, frame in (
        ("30%/2000K", build_v2_command(0xF0, 0, bytes([30, 20, 50, 0, 0]))),
        ("30%/9900K", build_v2_command(0xF0, 0, bytes([30, 99, 50, 0, 0]))),
        ("40.5%", build_cct_command(40.5, 4000)),
        ("99.9%", build_cct_command(99.9, 4000)),
    ):
        await p.send(frame, label)
        await asyncio.sleep(0.6)
        reply = await p.query(RECORD_LAST_FRAME)
        p.log("RESULT", f"{label}: {reply and reply.hex()}")
    for brightness in range(10, 101, 10):
        await p.send(build_cct_command(brightness, 3000), f"burst {brightness}")
    for delay in (0.0, 0.2, 0.5, 1.0):
        await asyncio.sleep(delay)
        reply = await p.query(RECORD_LAST_FRAME)
        p.log("RESULT", f"burst +{delay}s: {reply and reply.hex()}")
    for brightness in (21, 22, 23):
        await p.send(build_cct_command(brightness, 4100), f"race {brightness}")
        reply = await p.query()
        p.log("RESULT", f"immediate poll after {brightness}: {reply and reply.hex()}")


@experiment
async def brightness_sweep(p: Probe) -> None:
    """Set every brightness 0-100 and read the MCU's report back."""
    for brightness in range(101):
        got = await p.brightness_after(build_cct_command(brightness, 5000))
        p.log("RESULT", f"set {brightness} -> {got}")


@experiment
async def panel_log(p: Probe, duration: float = 180.0) -> None:
    """Poll 03/A0/A3 while someone uses the panel; log every change."""
    last: dict[int, bytes | None] = {}
    deadline = time.monotonic() + duration
    p.log("RESULT", "use the panel now")
    while time.monotonic() < deadline:
        for record in (RECORD_LAST_FRAME, SUB_STATUS_CCT, SUB_STATUS_EFFECT):
            reply = await p.query(record, timeout=1.5)
            if last.get(record) != reply:
                p.log("CHANGE", f"record {record:02x}: {reply and reply.hex()}")
                last[record] = reply
        await asyncio.sleep(0.3)


# derives-from: FX-03 @758439f427
# derives-from: FX-04 @bb4ef761d4
# derives-from: FX-05 @9cdb501975
# derives-from: GL-01 @fc277b601c
# derives-from: PW-07 @285f8b8b60
# derives-from: RB-03 @2dfd4353aa
# derives-from: RB-05 @e43ecad1bf
# derives-from: RB-06 @36eb9aecaa
# derives-from: RB-07 @b15d1f8eda
# derives-from: RB-08 @7594f0b884
# derives-from: RB-10 @f671c98ed2
# derives-from: RB-15 @04e611381f
# derives-from: VR-01 @9eb521c451
# derives-from: VR-02 @5250beb4f3
@experiment
async def verify(p: Probe) -> None:
    """Re-check every specific claim in docs/live/sl60iibi.md; PASS/FAIL each."""
    results: list[tuple[str, bool, str]] = []

    def check(fid: str, ok: bool, detail: str) -> None:
        results.append((fid, ok, detail))
        p.log("CHECK", f"{'PASS' if ok else 'FAIL'} {fid}: {detail}")

    async def rec(record: int, timeout: float = 2.0) -> bytes | None:
        start = len(p.rx)
        await p.send(build_status_request(record=record), f"query {record:02x}")
        if record == RECORD_LAST_FRAME:
            # whichever record the MCU wrote last, gel echo (A4) included
            want = lambda e: e[3] == RESPONSE_OPCODE and 0xA0 <= e[4][0] <= 0xAA  # noqa: E731
        else:
            want = lambda e: e[3] == RESPONSE_OPCODE and e[4][:1] == bytes([record])  # noqa: E731
        event = await p.wait_for(want, start, timeout)
        return event[4] if event else None

    async def cct(b: float, k: int, settle: float = 0.7) -> None:
        await p.send(build_cct_command(b, k), f"cct {b}/{k}")
        await asyncio.sleep(settle)

    async def clean_cycle() -> None:
        await p.send(POWER_OFF, "off")
        await asyncio.sleep(2)
        await p.send(POWER_ON, "on")
        await asyncio.sleep(5)

    await clean_cycle()
    await cct(50, 4000)

    # versions
    v2 = await p.query(SUB_STATUS_CCT, data_byte=2)
    check("VR-01", bool(v2) and v2[:7] == bytes.fromhex("af20000066ffff"), f"FD 02 -> {v2 and v2.hex()}")
    v3 = await p.query(SUB_STATUS_CCT, data_byte=3)
    check("VR-02", bool(v3) and v3[:2] == bytes.fromhex("af30"), f"FD 03 -> {v3 and v3.hex()}")

    # echo then report; a no-op leaves the echo
    await p.send(build_cct_command(37, 4100), "cct 37/4100")
    await asyncio.sleep(0.6)
    r = await rec(SUB_STATUS_CCT)
    check("RB-03", bool(r) and r[1] == 37 and classify_status(r) == "report", f"report 0.6 s after a change: {r and r.hex()}")
    await cct(37, 4100)
    r = await rec(SUB_STATUS_CCT)
    check("RB-03", bool(r) and r[1] == 37 and classify_status(r) == "echo", f"after a no-op repeat, echo stays: {r and r.hex()}")

    # records and the current mode
    await cct(33, 3300)
    a0 = await rec(SUB_STATUS_CCT)
    last = await rec(RECORD_LAST_FRAME)
    check("RB-06", bool(last) and last[:3] == bytes([0xA0, 33, 33]), f"after CCT, 03 -> {last and last.hex()}")
    await p.send(build_effect_command(5, 44, 0), "effect 5 at 44")
    await asyncio.sleep(0.8)
    last = await rec(RECORD_LAST_FRAME)
    a0_after = await rec(SUB_STATUS_CCT)
    a3 = await rec(SUB_STATUS_EFFECT)
    check("RB-06", bool(last) and last[:4] == bytes([0xA3, 44, 5, 0]), f"after effect, 03 -> {last and last.hex()}")
    check("RB-05", a0 == a0_after, f"A0 frozen while an effect runs: {a0 and a0.hex()} / {a0_after and a0_after.hex()}")
    check("FX-05", bool(a3) and a3[:4] == bytes([0xA3, 44, 5, 0]), f"A3 = effect 5 at 44: {a3 and a3.hex()}")
    await cct(50, 4000)
    a3_after = await rec(SUB_STATUS_EFFECT)
    check("RB-05", a3_after == a3, f"A3 frozen after returning to CCT: {a3_after and a3_after.hex()}")

    # unrecognised end byte repeats the previous reply
    first = await rec(SUB_STATUS_CCT)
    start = len(p.rx)
    await p.send(build_status_request(record=0xFF), "query end FF")
    ev = await p.wait_for(lambda e: e[3] == RESPONSE_OPCODE, start, 2.0)
    check("RB-07", bool(ev) and ev[4] == first, f"FF after A0 -> {ev and ev[4].hex()}")
    first = await rec(SUB_STATUS_EFFECT)
    start = len(p.rx)
    await p.send(build_status_request(record=0xAB), "query end AB")
    ev = await p.wait_for(lambda e: e[3] == RESPONSE_OPCODE, start, 2.0)
    check("RB-07", bool(ev) and ev[4] == first, f"AB after A3 -> {ev and ev[4].hex()}")

    # a long record arrives segmented
    r = await rec(0xA7, timeout=3.0)
    check("RB-08", r == bytes.fromhex("a70d6409000a00000100ff64dc"), f"A7 reassembled -> {r and r.hex()}")
    await asyncio.sleep(6)   # let its unacknowledged resends finish

    # effects: invalid symbol, speed overflow
    await p.send(build_effect_command(6, 40, 0), "effect 6")
    await asyncio.sleep(0.8)
    await cct(50, 4000)
    await p.send(build_effect_command(12, 40, 0), "invalid effect 12 from CCT")
    await asyncio.sleep(0.8)
    last = await rec(RECORD_LAST_FRAME)
    check("FX-03", bool(last) and last[0] == 0xA3 and last[2] == 6, f"invalid 12 -> {last and last.hex()} (stored effect 6)")
    for (sym, speed), (want_sym, want_gear) in (((1, 3), (3, 0)), ((1, 9), (7, 0)), ((3, 4), (4, 0))):
        await cct(50, 4000)
        await p.send(build_effect_command(sym, 50, speed), f"effect {sym} speed {speed}")
        await asyncio.sleep(1.0)
        last = await rec(RECORD_LAST_FRAME)
        ok = bool(last) and last[2] == want_sym and last[3] == want_gear
        check("FX-04", ok, f"{sym}/speed {speed} -> {last and last.hex()} (expect effect {want_sym} gear {want_gear})")

    # brightness 0 as off (PW-07)
    for zero, restore in (
        (build_cct_command(0, 4000), build_cct_command(50, 4000)),
        (build_effect_command(6, 0, 0), build_effect_command(6, 40, 0)),
    ):
        await p.send(restore, "on")
        await asyncio.sleep(0.8)
        await p.send(zero, "brightness 0")
        await asyncio.sleep(0.8)
        off = await rec(RECORD_CURRENT)
        await p.send(restore, "restore")
        await asyncio.sleep(0.8)
        on = await rec(RECORD_CURRENT)
        check("PW-07", bool(off) and bool(on) and off[1] == 0 and on[1] == restore[1]
              and off[0] == on[0], f"0 -> {off and off.hex()}, restore -> {on and on.hex()}")
    await cct(50, 4000)

    # gels (GL-01, RB-15)
    for version, echoed in ((1, False), (2, False), (0, True)):
        before = await rec(RECORD_CURRENT)
        gel = build_color_chip_command(40, brand=1, number=0, sub_brand=2, version=version)
        start = len(p.rx)
        await p.send(gel, f"gel version {version}")
        await asyncio.sleep(1.0)
        after = await rec(RECORD_CURRENT)
        if echoed:
            check("RB-15", bool(after) and after[:6] == bytes([0xA4]) + gel[1:6],
                  f"F4 -> 03 {after and after.hex()}")
        else:
            check("GL-01", after == before, f"F8 v{version}: 03 {before and before.hex()} -> {after and after.hex()}")
    await cct(50, 4000)

    # limits
    for label, frame, want in (
        ("2000 K", build_v2_command(0xF0, 0, bytes([30, 20, 50, 0, 0])), (30, 28)),
        ("9900 K", build_v2_command(0xF0, 0, bytes([30, 99, 50, 0, 0])), (30, 65)),
        ("40.5 %", build_cct_command(40.5, 4000), (40, 40)),
    ):
        await p.send(frame, label)
        await asyncio.sleep(0.7)
        r = await rec(SUB_STATUS_CCT)
        check("limits", bool(r) and (r[1], r[2]) == want, f"{label} -> {r and r.hex()}")

    # power writes no record
    await cct(50, 4000)
    before = await rec(RECORD_LAST_FRAME)
    await p.send(POWER_OFF, "off")
    await asyncio.sleep(1)
    off = await rec(RECORD_LAST_FRAME)
    await p.send(POWER_ON, "on")
    await asyncio.sleep(5)
    on = await rec(RECORD_LAST_FRAME)
    check("RB-10", before == off == on, f"03 across off/on: {before and before.hex()} / {off and off.hex()} / {on and on.hex()}")

    await clean_cycle()
    await cct(50, 4000)
    passed = sum(ok for _, ok, _ in results)
    p.log("RESULT", f"{passed}/{len(results)} checks passed")
    for fid, ok, detail in results:
        if not ok:
            p.log("RESULT", f"FAILED {fid}: {detail}")


async def run(name: str, device: str, state: Path, log: Path | None) -> None:
    """Connect and run one experiment."""
    handle = log.open("a") if log else None
    try:
        async with GodoxController(device, state) as controller:
            probe = Probe(controller, handle)
            probe.log("--", f"experiment {name}")
            await EXPERIMENTS[name](probe)
    finally:
        if handle:
            handle.close()


def main(argv: list[str] | None = None) -> int:
    """Command-line entry point."""
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    parser.add_argument("experiment", nargs="?", choices=sorted(EXPERIMENTS))
    parser.add_argument("--device")
    parser.add_argument("--state", type=Path, default=Path("mesh_state.json"))
    parser.add_argument("--log", type=Path)
    parser.add_argument("--list", action="store_true")
    args = parser.parse_args(argv)
    if args.list or not args.experiment:
        for name, fn in sorted(EXPERIMENTS.items()):
            print(f"{name:18s} {(fn.__doc__ or '').strip().splitlines()[0]}")
        return 0
    if not args.device:
        parser.error("--device is required")
    asyncio.run(run(args.experiment, args.device, args.state, args.log))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
