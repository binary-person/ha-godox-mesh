<!-- live-record radioId=003A -->
# SL60II Bi: live hardware record

What one real light did, measured on 2026-09-22. Each section starts from what
the firmware and app layers predict ([../firmware/bt-chip.md](../firmware/bt-chip.md),
[../apk/README.md](../apk/README.md)) and then shows what the hardware
did, with raw frames.

| | |
|---|---|
| Model | SL60II Bi, `radioId` 003A |
| Bluetooth chip | LK8620, firmware `0x66` (see [Versions](#versions)) |
| MCU | Sinowealth SH79F6442P (8-bit 8051), identified from the board by its owner. No firmware is published for it, so nothing here can be checked against MCU code — see [../firmware/mcu/README.md](../firmware/mcu/README.md) |
| Setup | factory reset, provisioned fresh as node `0x0002`, one proxy connection, every inbound message logged with timestamp and sequence number |
| Harness | `godox_mesh_bt.research.live_probe` — see [README.md](README.md) |
| Repeatability | `live_probe verify` re-checks the claims here and prints PASS/FAIL per finding; all passed in consecutive runs on 2026-09-22 and 2026-09-24 |

Frames are shown as the 8-byte V2 payload after the `0x0211F1` opcode.
"Report" means a frame the MCU wrote; "echo" means the MCU's copy of a command
it received (see [Who writes the cache](#who-writes-the-cache)).

## Versions

**Firmware predicts:** `FD 02` returns the version compiled into the
Bluetooth image, `AF 20 00 00 66 FF FF` on LK8620 v66
([§4.2](../firmware/bt-chip.md#42-fd-02-ble-version-0x3016)). `FD 03` returns
the MCU version block; with the block's ROM default, a light whose MCU has sent
no `AD` frame answers `AF 30 00 00 00 FF FF`
([§4.3](../firmware/bt-chip.md#43-fd-03-mcu-version-0x2f44-and-the-block-at-0x84b15c)).

**Observed:**

```
FD 02  →  af 20 00 00 66 ff ff
FD 03  →  af 30 ff ff ff ff ff
```

The `FD 02` reply is the predicted one. The `FD 03` reply is not the ROM
default: bytes 2–4 are `ff ff ff` where the default gives `00 00 00`. These
captures do not show which of the block's two other sources (a valid block in
flash at `0x78000`, or an MCU `AD` frame) put `ff` there.

## Who writes the cache

**Firmware predicts:** `FD` is answered from RAM on the Bluetooth chip, and the
`A0` record has exactly one writer — frames arriving from the MCU over UART. The
Bluetooth chip never copies a phone command into a record.

**Observed:** every command produces two MCU writes.

```
t=8.761  sent   f0 28 2d 32 00 00 00 08    set 40 % / 4500 K
t=8.870  A0  →  a0 28 2d 32 00 00 00 34    echo: the command's own bytes, sub-byte F→A
t=8.929  A0  →  a0 28 2d 32 ff ff 01 ..    report: MCU state (bytes 4–6 = ff ff 01)
```

- The **echo** arrives within about 50 ms. It carries the command's tail
  unchanged — curve, tint and tenths for `F0` (`00 00 <tenths>`), `ff ff ff`
  for `F3`. It is a copy of the input, not a statement about the light.
- The **report** follows by about 150–200 ms, and only **when the MCU's state
  changed**. A command that changes nothing leaves the echo in the cache
  indefinitely:

```
sent 66 %/6000 K twice   →  a0 42 3c 32 00 00 00 89   (echo stays; no report follows)
sent 40.9 % after 40.5 % →  a0 28 28 32 00 00 09 7a   (MCU floors tenths: no change, echo stays)
```

Every report seen on this light since the 2026-09-22 factory reset ends
`ff ff 01`. The `ff ff 03` ending captured in an earlier session never
appeared (see [Earlier session](#earlier-session)).

## Polling around a command

A poll's answer depends on how long after a command it lands:

| Poll lands | Answer |
|---|---|
| a few ms after the command | the **previous** state — a poll sent right after setting 21 % over 100 % read `a0 64 …` (100 %) |
| ~50–150 ms after | the MCU's **echo** — `a0 28 2d 32 00 00 00` at +53 ms after setting 40 %/4500 K |
| after ~200 ms | the MCU's **report** — `… ff ff 01` from +110 ms onward in the same capture |

115 status replies were logged over one session: every query got exactly one
reply, and none arrived unasked. **An 8-byte reply is never retransmitted**, and
no `0xE0` acknowledgement is needed.

Replies longer than that are different. `A7`–`AA` do not fit one network PDU,
so the light sends them as a two-segment transport message and waits for a
segment acknowledgement. The test host sent none, so the light resent the
whole message about every 0.66 s, eight times over about five seconds. **While
it does, it answers no other query**: `A8` asked 4 s after `A7` got no reply
at all. The harness reassembles the segments; a reader that cannot sees no reply.

## The records

**Firmware predicts:** `FD 01` with end byte `A0`–`AA` returns that record, and
end byte `0x03` returns a copy of whichever frame the MCU sent most recently.

| Request end byte | Content on this light |
|---|---|
| `A0` | last colour-temperature state: `[1]` brightness, `[2]` K÷100, `[3]` `0x32` |
| `A3` | last effect: `[1]` brightness, `[2]` symbol, `[3]` gear |
| `03` | the MCU's most recent frame — its first byte is the **current mode** |
| `A1`, `A2`, `A4` | static: `a1 0a 22 01 45 ff 01`, `a2 0a bd fb e7 4f 01`, `a4 0a 01 00 14 14 01` (modes this model does not have) |
| `A5` | empty: `a5 00 ff ff ff ff ff` |
| `A6` | battery: `a6 01 00 00 64 ff ff` (state 1, 100 %, a mains light) |
| `A7`–`AA` | static, and longer than one network PDU, so they arrive **segmented** (see [Polling around a command](#polling-around-a-command)): `a7 0d 64 09 00 0a 00 00 01 00 ff 64`, `a8 0b 64 09 01 00 00 01 ff ff`, `a9 0c 64 09 00 85 85 85 00 00 00`, `aa 09 64 09 01 00 02 ee` — each byte-identical to the firmware's boot value |
| anything else (`FF`, `AB`–`AF`, …) | **a repeat of the previous reply**, whatever was asked last: `FF` after `A0` returned the `A0` frame; `AB` after `A3` returned the `A3` frame |

`A0` and `A3` are each **"last set" memories for their own mode**. `A0` stays
frozen while an effect runs; `A3` stays frozen after returning to colour
temperature. Neither says which mode is active. Record `03` does:

| After | `03` | `A0` | `A3` |
|---|---|---|---|
| CCT 33 %/3300 K | `a0 21 21 32 ff ff 01` | same | unchanged |
| Effect 5 at 44 % | `a3 2c 05 00 ff ff 01` | unchanged | same as `03` |
| CCT 66 %/6000 K | `a0 42 3c 32 ff ff 01` | same | unchanged |

## Panel changes

**Firmware predicts:** the MCU sends `A0`–`AA` frames over UART when it changes
state, which refreshes the cache; nothing is pushed to the phone.

**Observed** (3-minute log of `03`/`A0`/`A3` polled every ~0.5 s while the
panel was used):

- brightness knob: `A0 [1]` followed live — 50, 3, 0, 1, 2, 46, 90, 100, 16
- colour temperature: `A0 [2]` followed live — 4000 → 3300 → 2800 → 3100 K
- effect selection: `03` switched to `A3` at the moment of selection; symbols
  followed in panel order
- effect gear: `A3 [3]` followed live — Flash 0→2→1, Lightning 0→1→2
- effect brightness: `A3 [1]` followed live
- back to colour temperature: `03` switched back to `A0`
- power button: nothing changed anywhere

No unsolicited vendor message arrived at any point. Panel changes are visible
only by polling.

## Power

Nothing reports power state:

- `FE 01` / `FE 00` and the panel power button change no record, including `03`.
- A light polled while off reports its retained brightness, as if it were on.
- The standard Generic OnOff model answers `01` whether the light is on or
  off, and the node publishes a Generic OnOff Status of `01` to `0xFFFF` every
  15.000 s. These SIG models do not drive the light; only the vendor opcode
  does.

## Effects

The catalogue lists this model's effects as symbols `{1, 3, 4, 5, 6, 7, 8}`:
Flash Light (3 gears), Lightning (3 gears), TV, Broken Bulb, Candle, Fire,
Firework.

**Accepted symbols** are exactly the catalogue's. Each of 0–20 was sent from
colour-temperature mode and read back from `A3`:

- `1, 3–8` → reported as sent.
- anything else → the MCU enters effect mode on its **stored** effect, and
  reports that one (sending 12 after 8 reports 8). Sent while that effect is
  already running, an invalid symbol changes nothing, so the echo stays.

**Speed is an index into one flat table**, laid out in catalogue order:

```
index:   0  1  2 | 3  4  5 | 6   7   8   9   10
effect:  Flash   | Lightng | TV  BB  Cdl Fire Firework
gear:    0  1  2 | 0  1  2 | 0   0   0   0   0
```

`(symbol, speed)` resolves to `base(symbol) + speed` with no bound against that
effect's own gear count, for the two multi-gear effects:

| Sent | Reported | | Sent | Reported |
|---|---|---|---|---|
| Flash, speed 3 | Lightning, gear 0 | | Lightning, speed 3 | TV |
| Flash, speed 4 | Lightning, gear 1 | | Lightning, speed 4 | Broken Bulb |
| Flash, speed 6 | TV | | Lightning, speed 7 | Firework |
| Flash, speed 9 | Fire | | Lightning, speed 8 | Lightning, speed 8 (past the end) |
| Flash, speed 11+ | Flash, speed 11+ (past the end) | | | |

24 of 24 combinations matched. Past index 10 the MCU reports the raw speed as
sent; what it then does with an index outside its table is unknown, so such a
value must not be sent. TV, Broken Bulb and Firework reported speed 0 for any
speed sent; Candle ignored speeds 1–255 (no report followed, so the state did
not change); Fire was not tested. The panel steps through effects in this same
flat order.

Effect brightness 0–100 is accepted and reported.

## Polling under load

Could heavy polling or rapid commands disturb readback? At one poll every
10 s, each run below compresses many hours of polling.

| Run | Load | Result |
|---|---|---|
| bare polls, no commands | 3,976 `A0` polls in 246 s, `03`/`A3` every 50th | no value changed; no timeouts |
| sets, bursts and slider sweeps, 40–60 % | 375 sets with a poll after each step | every settled reading matched the last set |
| overlapping sets and polls, 40–60 %, 4000 K | ~23,500 random sets and ~23,500 unawaited polls in 515 s, 0–30 ms apart | 0 mismatches; 9 polls unanswered |
| same, 2800 K | 2,787 sets in 58 s | 0 mismatches |
| same, 1–100 %, 2800 K | 12,217 sets in 257 s | 0 mismatches |

"Overlapping" means the sets and polls ran as two independent streams, each
waiting 0–30 ms between frames and never for a reply; only the radio writes
were serialised, so every frame had its own sequence number. After each 1–3 s
episode both streams stopped, and 0.5 s later one poll was compared with the
last value sent.

## Rapid effect changes stall effect readback

With effect and colour commands sent 0–30 ms apart, the MCU's status frames
sometimes arrive at the Bluetooth chip back to back, and a reply carries two to
four of them glued together — `a3 11 07 00 ff ff 01 | a3 36 01 00 ff ff 01`,
for example. Every glued frame is a valid record. The reply is then longer than
one network PDU, so it goes out segmented, the light resends it for about five
seconds waiting for an acknowledgement the test host never sent, and it answers
no other query meanwhile.

Over one 200 s run (4,124 commands, 4,137 overlapping polls): 30 glued replies,
and 12 of 494 settled `A3` checks timed out. No reading was ever a wrong value.
It is a race, so it is reported as a rate rather than checked by `verify`.

## Brightness 0 as off

Checked twice through, with record `03` read 0.8 s after each command:

```
cct 50 %/4000 K         a0 32 28 32 ff ff 01
cct 0 %                 a0 00 28 32 ff ff 01     report: brightness 0
cct 0 % again           a0 00 28 32 00 00 00     no change, so only the echo
cct 50 %                a0 32 28 32 ff ff 01     restored
effect 6 (Candle) 40 %  a3 28 06 00 ff ff 01
effect 6 at 0 %         a3 00 06 00 ff ff 01     brightness 0, effect kept
effect 6 at 40 %        a3 28 06 00 ff ff 01     restored
```

## Gels

With the light at 50 %/4000 K, each gel frame was sent and record `03` read a
second later:

| Frame | Sent | Record `03` after |
|---|---|---|
| `F4` (gel version 0), L-GEL 600 | `f4 28 01 00 14 14 00 69` | `a4 28 01 00 14 14 00` — the echo, in `A4` |
| `F8` 8-byte (version 1) | `f8 0b 28 00 01 00 00 00 00 00 94` | unchanged |
| `F8` 10-byte (version 2) | `f8 0d 28 00 01 00 00 00 00 00 02 00 a5` | unchanged |

The same for L-GEL COR. 212. No report followed the `F4` echo, and neither `F8`
form produced any frame. The catalogue gives this model no gel mode; these
frames came from the test harness.

## Register reads

Reads of control mode (`fc 07 03 01 00 01 23`), smoothness
(`fc 07 03 04 00 01 16`) and motion recognition (`fc 07 03 07 00 01 ..`) got no
reply. The SL60II Bi has none of those settings.

## Colour temperature and brightness limits

| Sent | Reported |
|---|---|
| 2000 K | 2800 K (clamped) |
| 9900 K | 6500 K (clamped) |
| 40.5 %, 99.9 % | 40 %, 99 % (tenths floored) |
| ten commands back to back | the last one, 200 ms later |

## Earlier session

In an earlier session, before the factory reset of 2026-09-22, this light was
tested once as a comparison for the SL200III Bi. The session was not dated
and no capture log survives; two frames were recorded:

```
commanded 25 %/3100 K   a0 19 1f 32 ff ff 03
panel     31 %/6500 K   a0 1f 41 32 ff ff 03
```

Both carry the requested brightness and colour temperature, including the
colour temperature set on the panel. Re-read with
[Who writes the cache](#who-writes-the-cache): the commanded frame is in report
form (`ff ff` in bytes 4–5), not the echo. Byte 6 is `03`; every report since
the factory reset has `01`.

## Open

The first four are answerable with a live test on this light; only the fourth
needs a power cycle.

- Whether a colour or effect command sent while off also turns the light on.
- Whether one brightness is shared between colour temperature and an effect.
- Whether an effect's gear survives a colour-temperature command.
- How soon a change is saved, and what the light boots into.
- Whether other 8051-MCU models (the SL200III Bi uses the same SH79F6442P) behave the
  same. See [sl200iiibi.md](sl200iiibi.md).

## Results

One row per conclusion this record tests, read by `scripts/build_ir.py`.
`confirmed` is the only passing result; a `contradicted` result means the
conclusion must be narrowed or dropped (`tests/test_ir.py`).

| Finding | Result | Where |
|---|---|---|
| [RB-01](../consolidated/protocol.md#rb-01-a-status-request-is-answered-by-the-bluetooth-chip-from-ram-never-by-the-mcu) | confirmed | [Polling under load](#polling-under-load) |
| [RB-02](../consolidated/protocol.md#rb-02-only-the-mcu-writes-a-status-record-the-bluetooth-chip-never-copies-a-phone-command-into-one) | confirmed | [Who writes the cache](#who-writes-the-cache) |
| [RB-03](../consolidated/protocol.md#rb-03-after-each-command-it-acts-on-the-mcu-writes-an-echo-of-the-command-then-a-report--but-only-if-its-state-changed) | confirmed | [Who writes the cache](#who-writes-the-cache) |
| [RB-04](../consolidated/protocol.md#rb-04-a-poll-soon-after-a-command-returns-the-previous-state-then-the-echo-then-the-report) | confirmed | [Polling around a command](#polling-around-a-command) |
| [RB-05](../consolidated/protocol.md#rb-05-the-end-byte-selects-a-record-a0-is-the-last-colour-temperature-state-and-a3-the-last-effect) | confirmed | [The records](#the-records) |
| [RB-06](../consolidated/protocol.md#rb-06-end-byte-03-returns-the-mcus-most-recent-frame-and-so-normally-the-current-mode) | confirmed | [The records](#the-records) |
| [RB-07](../consolidated/protocol.md#rb-07-any-other-end-byte-returns-the-previous-reply-again) | confirmed | [The records](#the-records) |
| [RB-08](../consolidated/protocol.md#rb-08-records-a7aa-are-913-bytes-so-their-replies-are-segmented-and-resent-for-about-five-seconds-when-not-acknowledged) | confirmed | [Polling around a command](#polling-around-a-command) |
| [RB-10](../consolidated/protocol.md#rb-10-no-record-carries-power-state-on-the-tested-mcu) | confirmed | [Power](#power) |
| [RB-11](../consolidated/protocol.md#rb-11-panel-brightness-changes-reach-the-records-and-are-visible-only-by-polling) | confirmed | [Panel changes](#panel-changes) |
| [RB-13](../consolidated/protocol.md#rb-13-sustained-polling-and-commands-do-not-corrupt-readback) | confirmed | [Polling under load](#polling-under-load) |
| [RB-14](../consolidated/protocol.md#rb-14-rapid-effect-changes-can-glue-status-frames-into-one-oversized-reply-and-stall-readback-for-about-five-seconds) | confirmed | [Rapid effect changes stall effect readback](#rapid-effect-changes-stall-effect-readback) |
| [PW-01](../consolidated/protocol.md#pw-01-fe-00-turns-a-light-on-and-fe-01-turns-it-off-the-app-sends-each-twice) | confirmed | [Power](#power) |
| [PW-02](../consolidated/protocol.md#pw-02-the-standard-generic-onoff-model-is-not-connected-to-the-light) | confirmed | [Power](#power) |
| [FX-01](../consolidated/protocol.md#fx-01-each-model-has-its-own-effect-symbols-on-the-older-frame-the-symbol-is-the-catalogue-id-minus-one) | confirmed | [Effects](#effects) |
| [FX-03](../consolidated/protocol.md#fx-03-an-unknown-symbol-sent-from-colour-temperature-mode-starts-the-stored-effect) | confirmed | [Effects](#effects) |
| [FX-04](../consolidated/protocol.md#fx-04-effect-speed-is-not-bounded-per-effect-a-speed-past-an-effects-gears-selects-another-effect) | confirmed | [Effects](#effects) |
| [FX-05](../consolidated/protocol.md#fx-05-the-running-effect-its-gear-and-its-brightness-can-be-read-back) | confirmed | [The records](#the-records) |
| [VR-01](../consolidated/protocol.md#vr-01-fd-02-returns-the-bluetooth-firmware-version-compiled-into-the-image) | confirmed | [Versions](#versions) |
| [VR-02](../consolidated/protocol.md#vr-02-fd-03-returns-the-mcu-version-block-the-bluetooth-chip-holds) | confirmed | [Versions](#versions) |
| [TR-02](../consolidated/protocol.md#tr-02-each-reply-is-sent-once-and-an-8-byte-reply-never-repeats) | confirmed | [Polling around a command](#polling-around-a-command) |
| [TR-03](../consolidated/protocol.md#tr-03-b0-and-e0-belong-to-the-uart-the-phone-never-sees-b0-and-never-needs-to-send-e0) | confirmed | [Polling around a command](#polling-around-a-command) |
| [TR-07](../consolidated/protocol.md#tr-07-a-light-without-the-register-does-not-answer-a-register-read) | confirmed | [Register reads](#register-reads) |
| [RB-16](../consolidated/protocol.md#rb-16-panel-colour-temperature-changes-reach-the-records) | confirmed | [Panel changes](#panel-changes) |
| [PW-07](../consolidated/protocol.md#pw-07-brightness-0-works-as-off-and-the-next-non-zero-brightness-restores-the-light) | confirmed | [Brightness 0 as off](#brightness-0-as-off) |
| [RB-15](../consolidated/protocol.md#rb-15-f4-gel-frames-are-echoed-into-record-a4-which-is-the-gel-record) | confirmed | [Gels](#gels) |
| [GL-01](../consolidated/protocol.md#gl-01-an-sl60ii-bi-ignores-f8-gel-frames-entirely) | confirmed | [Gels](#gels) |

## Claims this record disproved

Earlier claims about this light that the record above contradicts. None is held
anywhere now; they are listed so they are not made again.

- "The reply shape depends on whether an effect is running" — [The records](#the-records)
- "Records A1, A3 and A4 are flash defaults that nothing changes" — [The records](#the-records)
- "A request padded with FF gets no reply" — [The records](#the-records)
- "In the A0 record, the second byte is the effect symbol while an effect runs" — [The records](#the-records)
- "Effect and effect speed can never be read back" — [Panel changes](#panel-changes)
- "A speed above what an effect supports is harmless; the firmware clamps it" — [Effects](#effects)
- "Replies are retransmitted until acknowledged, so send `E0`" — [Polling around a command](#polling-around-a-command)
