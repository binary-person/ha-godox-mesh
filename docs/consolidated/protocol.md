# Godox Bluetooth Mesh vendor protocol

The wire formats, and where behaviour is concerned, the finding that states it.
Frame layouts are in [commands.md](commands.md), generated from
`src/godox_mesh_bt/protocol_spec.json`, which `tests/test_protocol_spec.py` checks
byte for byte against the library's builders. Behaviour is stated below, under [Behaviour](#behaviour), one conclusion per ID,
and where each finding stands on each model is in
[standing.md](standing.md), and each model's protocol values in
[models/models.md](models/models.md).

The evidence behind both:

| Layer | Source | Document |
|---|---|---|
| Firmware, Bluetooth | Disassembly of the three Telink mesh images (LK8620, LK8720, LK8728B) | [firmware/bt-chip.md](../firmware/bt-chip.md) |
| Firmware, MCU | Disassembly of the 63 published MCU images (Cortex-M) | [firmware/mcu/README.md](../firmware/mcu/README.md) |
| App | The decompiled Godox Light 4.1.0 app | [apk/README.md](../apk/README.md) |
| Live | Measured on real lights | [live/](../live/README.md) |

The two lights tested live run an 8051 MCU whose firmware is not published, so
for them the live records are the only MCU evidence.

## Transport
<!-- derives-from: docs/apk/README.md#transport-summary @b1f2e3b187 -->
<!-- derives-from: docs/firmware/bt-chip.md#3-vendor-receive-path-0x2ea0 @a2c498012c -->
<!-- derives-from: PW-02 @8497aba3ce -->
<!-- derives-from: TR-01 @1b694a97ea -->

Standard Bluetooth SIG Mesh over the GATT Proxy bearer; only the access-layer
opcode is proprietary.

| | |
|---|---|
| Mesh Proxy Service | `0x1828`, Data In `0x2ADD`, Data Out `0x2ADE` |
| Company ID | `0x0211` (Telink Semiconductor) |
| Vendor model | `0x0211:0000`, element 0 |
| Request opcode | `0x0211F0` — wire bytes `F0 11 02` |
| Response opcode | `0x0211F1` — wire bytes `F1 11 02` |

The standard SIG models in the composition data are not connected to the light;
only the vendor opcode drives it (PW-02).

The light is two processors: the Telink chip runs the mesh and the MCU runs the
light, joined by a UART carrying the same frames. The Telink chip forwards every
vendor frame to the MCU unchanged and without checking its CRC, except `FD`,
which it answers itself; for `FC` it first remembers the requester (TR-01).

## Framing and CRC
<!-- derives-from: docs/apk/commands.md#frame-builders @e086fd610f -->
<!-- derives-from: docs/apk/README.md#transport-summary @b1f2e3b187 -->
<!-- derives-from: RB-08 @7594f0b884 -->

```
V2   [0] sub-command   [1..5] data (unused: FF)   [6] end byte   [7] CRC8 over [0..6]
V3   [0] sub-command   [1] length = body + 3      [2..] body     [last] CRC8
```

CRC8 is Dallas/Maxim, table-driven: `crc = TABLE[crc ^ byte]`. The app computes
it on send and never checks it on receive ([apk/commands.md](../apk/commands.md#frame-builders)).
A vendor message of more than 8 bytes does not fit one network PDU and is sent
segmented (RB-08); the app avoids that for what it sends with an extended bearer
on firmware ≥ 41 ([apk/README.md](../apk/README.md#transport-summary)).

## Commands

Every frame, by command kind, is in [commands.md](commands.md), generated from
the protocol spec.

Every command's callers, reply expectations and model gating in the app are in
[apk/commands.md](../apk/commands.md#every-command-the-app-sends).

How each command behaves on the lights -- limits, effects, gels, power -- is in
[Behaviour](#behaviour), one section per conclusion.

## Status and version requests
<!-- derives-from: docs/firmware/bt-chip.md#4-fd-answered-locally-0x2f34 @cb5e886957 -->
<!-- derives-from: docs/firmware/bt-chip.md#fd-04-on-lk8720-only @78364bbe66 -->
<!-- derives-from: docs/apk/commands.md#af-20-bt-version-and-pa-value @c9dec5a2b7 -->
<!-- derives-from: docs/apk/commands.md#af-30-product-and-mcu-version @fa0aacba45 -->
<!-- derives-from: RB-01 @7146695752 -->
<!-- derives-from: TR-02 @cd25b95d1e -->
<!-- derives-from: VR-01 @9eb521c451 -->
<!-- derives-from: VR-02 @5250beb4f3 -->

`FD` is answered by the Telink chip from RAM, once, on the response opcode
(RB-01, TR-02). Byte `[1]` selects the request:

| Request | Reply |
|---|---|
| `FD 01 … <end>` | a status record, selected by the end byte (below) |
| `FD 02` | `AF 20 00 00 <version> <variant> FF`: the Bluetooth version, compiled into the image (VR-01) |
| `FD 03` | `AF 30 <a> <b> <c> FF FF`: the MCU version block (VR-02); the app shows `a + b/100`, and parses `c` but then ignores it ([commands.md](../apk/commands.md#af-30-product-and-mcu-version)) |
| `FD 04` | LK8720 only: `AF 40 …`, arms Bluetooth OTA; other images do not answer |

### Records
<!-- derives-from: docs/firmware/bt-chip.md#41-fd-01-record-read-0x2fbe @fa041b3fb6 -->
<!-- derives-from: docs/apk/commands.md#a6-battery @9765c63d98 -->
<!-- derives-from: docs/firmware/mcu/README.md#battery-record-a6 @15b5854b70 -->
<!-- derives-from: RB-02 @fd5beaaf4e -->
<!-- derives-from: RB-03 @2dfd4353aa -->
<!-- derives-from: RB-04 @bc82b7060c -->
<!-- derives-from: RB-05 @e43ecad1bf -->
<!-- derives-from: RB-06 @36eb9aecaa -->
<!-- derives-from: RB-07 @b15d1f8eda -->
<!-- derives-from: RB-08 @7594f0b884 -->
<!-- derives-from: RB-10 @f671c98ed2 -->
<!-- derives-from: RB-11 @f2ffe05ab7 -->
<!-- derives-from: RB-14 @275a13c9ae -->
<!-- derives-from: RB-15 @04e611381f -->
<!-- derives-from: ST-08 @985732b5ab -->
<!-- derives-from: ST-09 @bd6bfb9617 -->

| End byte | Record |
|---|---|
| `A0` | the last colour-temperature state: `[1]` brightness, `[2]` K÷100 (RB-05) |
| `A3` | the last effect on `F3` lights: `[1]` brightness, `[2]` symbol, `[3]` gear (RB-05, FX-05); `F7` lights use `A7` (ST-08) |
| `03` | the MCU's most recent frame — normally the current mode (RB-06) |
| `A4` | the gel record on the SH79F6442P; takes an `F4` echo (RB-15); other families use `A8` (ST-08) |
| `A6` | battery: `[1]` state, `[2]` hours, `[3]` minutes, `[4]` bit 7 option, bits 0–6 percentage; the app reads only this record ([commands.md](../apk/commands.md#a6-battery)); which families write it: [mcu/README.md](../firmware/mcu/README.md#battery-record-a6) (ST-08) |
| `A1`, `A2` | HSI and RGB on some families (ST-08); static on a light without those modes |
| `A5` | written by no traced MCU; empty on the light tested |
| `A7`–`AA` | 9–13-byte records: effect, gel, RGB and xy on some families (ST-08); the reply is segmented (RB-08) |
| any other | the previous reply again (RB-07) |

Only the MCU writes a record (RB-02), and what it writes, and when, depends on
its family (ST-08, ST-09). On the lights tested, after each command it acts on
the MCU writes an echo of the command and then, if its state changed, a report;
a poll sees the previous state, then the echo, then the report (RB-03, RB-04).
No record carries power state (RB-10, ST-09). Panel changes reach the records
on some families only (RB-11, ST-09). Rapid commands can glue several
status frames into one oversized reply, which stalls readback for about five
seconds (RB-14).

### Acknowledgement
<!-- derives-from: TR-02 @cd25b95d1e -->
<!-- derives-from: TR-03 @da472594b2 -->
<!-- derives-from: RB-08 @7594f0b884 -->

None is needed. 8-byte replies are sent once (TR-02). `E0` is a UART frame the
Telink chip sends the MCU in answer to the MCU's `B0` control frames — factory
reset, sleep, MAC query, baud, retry suppression — and `B0` never reaches the
phone (TR-03). Segmented replies are the one case the light waits for an
acknowledgement, at the mesh transport layer: unacknowledged, it resends them for
about five seconds (RB-08).

## What the light sends unprompted
<!-- derives-from: docs/live/sl60iibi.md#panel-changes @ca17acfc89 -->
<!-- derives-from: docs/live/sl200iiibi.md#unsolicited-traffic @c534ac0136 -->
<!-- derives-from: docs/firmware/mcu/c7.md @6610e2f8b5 -->
<!-- derives-from: docs/firmware/bt-chip.md#6-the-uart-link @9dc8a9036c -->
<!-- derives-from: docs/apk/commands.md#0xdf-reports @d7485487f1 -->
<!-- derives-from: docs/consolidated/vendor-app-vs-integration.md#proxy-filter-and-what-reaches-the-phone @d8e5a068cc -->

Nothing on the vendor opcode, on the lights tested
([sl60iibi.md](../live/sl60iibi.md#panel-changes),
[sl200iiibi.md](../live/sl200iiibi.md#unsolicited-traffic)). By firmware, the
LT1 pixel light is the exception: it sends `DF` when its panel slot changes, and
in its switch mode sends a `C1` that broadcasts `FE 00`/`FE 01` to every light on
the mesh ([mcu/c7.md — C7](../firmware/mcu/c7.md)). The Telink image can
send three kinds when the MCU asks over the UART: `AC` to an `FC` requester, `DF`
reports, and `C1`, which injects a vendor command into the mesh
([firmware/bt-chip.md](../firmware/bt-chip.md#6-the-uart-link)). The app acts on
`DF` only for pixel lights ([commands.md](../apk/commands.md#0xdf-reports)).
`DF` goes to the group `0xFEF0`; the chip adds that group to its own proxy
filter whenever the client adds any address, so a `DF` reaches the client
connected through that light
([vendor-app-vs-integration.md](vendor-app-vs-integration.md#proxy-filter-and-what-reaches-the-phone)).

## Behaviour

What the lights do, one conclusion per section. Each is the synthesis of the
evidence it links; the hidden `derives-from` markers make a change to that
evidence fail the checks until this section is reviewed. **Applies to** is the
one authored field: which models the conclusion covers, as catalogue selectors
and MCU families (see [../README.md](../README.md#applies-to)). Where each has
been checked, model by model, is in [standing.md](standing.md).
**Frames** names the spec frames (`protocol_spec.json` ids) whose handling in
the library or the integration must honour the conclusion; `none` for one that
constrains no code. The trace ([../traceability/](../traceability/README.md))
checks that each has a marked point on its code chain.

### State

What a light holds, what changes it, and what survives. The per-family detail,
with addresses, is [mcu/README.md — state model](../firmware/mcu/README.md#state-model); the
app's own copy of a light's state is
[state.md — the app's model](../apk/state.md#the-apps-model-of-a-lights-state).
Mode numbering differs between families and is not part of the protocol; the
record a light writes says which mode it is in (ST-08).

The two lights tested run an MCU whose firmware is not published, so for them
the state model is only what the live records show (ST-08, ST-09). The live
tests still open there ([sl60iibi.md — open](../live/sl60iibi.md#open)) are
**confirmation on those two lights, not open questions about the protocol**:
whether a command while off turns the light on (PW-05), one shared brightness
(ST-01), whether an effect's gear survives a colour-temperature command
(ST-03), save timing and what the light boots into (ST-05 to ST-07), and
whether the SL200III Bi behaves as the SL60II Bi. The published firmware
already answers each of them for every family it contains; that is where those
conclusions' `mcu:` terms come from. It cannot answer them for the SH79F6442P,
which is in none of it ([mcu/README.md](../firmware/mcu/README.md#which-mcu-is-in-which-light)),
so for those two lights the live test is the only evidence, and its result
carries over to no other family. Brightness 0 as off in a colour or selfie
mode is not on the list: the firmware answers it for the published families
(PW-07), and both tested lights are bi-colour, with no colour mode to test.
<!-- derives-from: docs/live/sl60iibi.md#open @6b12fa4060 -->
<!-- derives-from: docs/firmware/mcu/README.md#which-mcu-is-in-which-light @335579edb2 -->

#### ST-01 A light keeps one brightness for all its modes
<!-- derives-from: docs/firmware/mcu/README.md#common-to-every-family @8501479613 -->
<!-- derives-from: docs/firmware/mcu/c1.md#how-far-each-c1-result-reaches @0f73ecba35 -->
<!-- derives-from: docs/firmware/mcu/c2.md#lp400bi-variables @b015d8c0f8 -->
<!-- derives-from: docs/firmware/mcu/c4.md#variables @71cbbbb47e -->
<!-- derives-from: docs/firmware/mcu/c5.md @849d73c624 -->
<!-- derives-from: docs/firmware/mcu/c8.md @cc018f9d65 -->
<!-- derives-from: docs/apk/state.md#the-apps-model-of-a-lights-state @cee026bf36 -->

- **Applies to:** `mcu:C1|C2|C4|C5|C8`
- **Frames:** `command:cct`, `command:effect`, `surface:effect-colour-block`, `command:gel`, `command:hsi`, `command:rgb`, `command:rgbw`, `command:xy`
- **Evidence:** [mcu/README.md — common to every family](../firmware/mcu/README.md#common-to-every-family), [C1](../firmware/mcu/c1.md#how-far-each-c1-result-reaches), [C2](../firmware/mcu/c2.md#lp400bi-variables), [C4](../firmware/mcu/c4.md#variables), [C5](../firmware/mcu/c5.md), [C8](../firmware/mcu/c8.md), [state.md — the app's model](../apk/state.md#the-apps-model-of-a-lights-state)
- Every mode command carries a brightness and writes the same variable, so gel at 30 %, then colour temperature at 80 %, then back to the gel on the panel, is 80 %. The app keeps one brightness for every mode too, so the two agree.
- Two exceptions: the UL150Bi II (ST-02), and the selfie register on five C1 lights (ML40Bi, ML40R, MA5R, MA5R Plus, ML100Bi), which keeps a brightness of its own. On the SH79F6442P lights the variable is not known; `A0` and `A3` are separate records (RB-05), which says nothing about the variable behind them.

#### ST-02 A UL150Bi II keeps separate brightness for colour temperature and for effects
<!-- derives-from: docs/firmware/mcu/c3.md#state-model @b08b85153d -->

- **Applies to:** `mcu:C3`
- **Frames:** none
- **Evidence:** [mcu/c3.md — state model](../firmware/mcu/c3.md#state-model)
- Colour temperature at 30 %, an effect at 80 %, back to colour temperature on the panel: 30 %. Every effect shares the one effect brightness.

#### ST-03 Leaving a mode keeps its parameters
<!-- derives-from: docs/firmware/mcu/README.md#common-to-every-family @8501479613 -->
<!-- derives-from: docs/apk/state.md#the-apps-model-of-a-lights-state @cee026bf36 -->

- **Applies to:** `mcu:C1|C2|C3|C4|C5|C8`
- **Frames:** none
- **Evidence:** [mcu/README.md — common to every family](../firmware/mcu/README.md#common-to-every-family), [state.md — the app's model](../apk/state.md#the-apps-model-of-a-lights-state)
- A mode command writes its own mode's parameters and the brightness, and nothing of the other modes; they come back when the panel returns to that mode. Every mode frame carries its full parameter set, so returning by command never depends on what was kept. The app keeps each mode's parameters too, and each `F7` effect's.

#### ST-04 The mode is the last mode command's, except on OP lights, which follow the displayed page
<!-- derives-from: docs/firmware/mcu/README.md#common-to-every-family @8501479613 -->
<!-- derives-from: docs/firmware/mcu/c5.md @849d73c624 -->
<!-- derives-from: docs/firmware/mcu/c1.md#ml100r-the-f7-selectors-it-takes @4eaa28dee4 -->
<!-- derives-from: docs/firmware/mcu/c1.md#brightness-0-and-the-selfie-register @95fc087330 -->

- **Applies to:** `mcu:C1|C2|C3|C4|C5|C8`
- **Frames:** `command:cct`, `command:effect`, `surface:effect-colour-block`, `command:gel`, `command:hsi`, `command:rgb`, `command:rgbw`, `command:xy`, `surface:register-selfie-cct`
- **Evidence:** [mcu/README.md — common to every family](../firmware/mcu/README.md#common-to-every-family), [C5](../firmware/mcu/c5.md), [ML100R](../firmware/mcu/c1.md#ml100r-the-f7-selectors-it-takes), [C1 — the selfie register](../firmware/mcu/c1.md#brightness-0-and-the-selfie-register)
- The selfie register is a mode command too: on the five C1 images that handle it, it sets the mode byte to its own mode, 6.
- An `F7` with an effect the light does not know still switches it to effect mode, with the previously stored effect (C1, C2, C4, C8; FX-03 is the same on the SH79F6442P). Where "unknown" starts differs: 17 on TP2R, 14 on LE300Bi, MG1200R, ML100R and SL RF, 12 on LP400Bi; on the LP800Bi, 10 does nothing and 11 is taken as 10. On the UL150Bi II an unknown `F3` symbol leaves the mode unchanged.
- No effect ends by itself in any traced family; some are one-shot, playing once per trigger and then staying dark in effect mode.
- A mode command a light does not handle changes nothing: many images ignore `FA`, `F2` or `F9` (see each family).

#### ST-05 Power is a flag outside the saved state, and lights boot on
<!-- derives-from: docs/firmware/mcu/README.md#common-to-every-family @8501479613 -->
<!-- derives-from: docs/firmware/mcu/c3.md#persistence-and-boot @e26261a7f6 -->
<!-- derives-from: docs/firmware/mcu/c6.md @5f81c80530 -->
<!-- derives-from: docs/firmware/mcu/c7.md @6610e2f8b5 -->

- **Applies to:** `mcu:C1|C2|C3|C4|C5|C8`
- **Frames:** `command:power`
- **Evidence:** [mcu/README.md — common to every family](../firmware/mcu/README.md#common-to-every-family), [C3](../firmware/mcu/c3.md#persistence-and-boot), [C6](../firmware/mcu/c6.md), [C7](../firmware/mcu/c7.md)
- `FE` sets or clears a flag and saves nothing; the flag is never persisted, so a light switched off with `FE 01` comes back on after a power cycle, in its saved state (ST-07).
- Some lights wait for their own power key at power-up instead: RS100Bi and RS100R stay off unless it is held for about 0.7 s, and one that booted off cannot be lit by any phone command; ML40Bi and ML100Bi wait for the key too (ML100Bi not when its Quick Boot option is saved). The UL150Bi II runs at boot only when its power switch is on (by inference from the board inputs), after its own standby reset, or when a saved flag and a board input say so; otherwise it boots into standby.
- On the UL150Bi II, `FE 01` zeroes the brightness and that zero *is* saved: after a power cycle the light is on at 0 %, and `FE 00` does not restore it (PW-06).
- The LT1 has no `FE` handler and boots off; on the EC7B nothing reads the flag.

#### ST-06 State is saved a short while after the last change, never on power loss
<!-- derives-from: docs/firmware/mcu/README.md#common-to-every-family @8501479613 -->

- **Applies to:** `mcu:C1|C2|C3|C4|C5|C6|C8`
- **Frames:** none
- **Evidence:** [mcu/README.md — common to every family](../firmware/mcu/README.md#common-to-every-family)
- The delay after the last command or panel change, by family:

| Family | Saved to | After |
|---|---|---|
| C1, TP and TPC | internal flash | ≈ 6 min |
| C1, MG, LA, LE, DL, MS60, RS60, M300R, ParTrix, MS15R | I²C EEPROM | ≈ 2 s |
| C1, ML80Bi, ML100R, ML150 RF, ML150Bi | internal flash | ≈ 2 s |
| C1, ML40Bi, ML40R, MA5R | internal flash | checked every 2 s, so within 2 s |
| C1, MA5R Plus; C30R; ML100Bi | internal flash | ≈ 2 s; ≈ 1 s; 1–2 s |
| C1, RS100Bi, RS100R | I²C EEPROM | ≈ 1.5 s |
| C2, C8 | internal flash | ≈ 0.75 s after a command, ≈ 1.25 s after the panel |
| C3 | internal flash | ≈ 2.4 s, and at once when the power switch goes off |
| C4 | I²C EEPROM | ≈ 0.5 s |
| C5 | I²C EEPROM | ≈ 0.55 s |
| C6 | internal flash | ≈ 2 s |

- Consequence: a change followed by a power cut inside that window is lost. On TP and TPC lights that window is minutes.

#### ST-07 A light boots into its saved mode and parameters
<!-- derives-from: docs/firmware/mcu/README.md#common-to-every-family @8501479613 -->
<!-- derives-from: docs/firmware/mcu/c1.md#gels-tp2r-v139 @f63de2d133 -->

- **Applies to:** `mcu:C1|C2|C3|C4|C5|C8`
- **Frames:** none
- **Evidence:** [mcu/README.md — common to every family](../firmware/mcu/README.md#common-to-every-family), [gels](../firmware/mcu/c1.md#gels-tp2r-v139)
- Not the gel number on TP, TPC and SL RF lights: it is not saved, so a light saved in gel mode boots showing entry 0 of its brand's gel table until a gel is set again (read from the absence of any code restoring it).

#### ST-08 Which record holds which mode depends on the family
<!-- derives-from: docs/firmware/mcu/README.md#common-to-every-family @8501479613 -->
<!-- derives-from: docs/live/sl60iibi.md#the-records @eb24704de8 -->

- **Applies to:** `mcu:SH79F6442P|C1|C2|C3|C4|C5|C6|C7|C8`
- **Frames:** `command:status`, `reply:battery`, `reply:status-record`
- **Evidence:** [mcu/README.md — common to every family](../firmware/mcu/README.md#common-to-every-family), [sl60iibi.md — the records](../live/sl60iibi.md#the-records)

| Family | CCT | HSI | RGB | gel | xy | effect |
|---|---|---|---|---|---|---|
| SH79F6442P | `A0` | — | — | `A4` (echo) | — | `A3` (`F3`) |
| C1, TP and TPC | `A0` | `A1` | `A2` | `A8` | none | `A7` |
| C1, MG full colour | `A0` | `A1` | `A9` | `A8` | `AA` | `A7` |
| C1, bi-colour | `A0` | | | | | `A7` |
| C2 | `A0` | `A1` | `A2` | `A8` (echo only) | | `A7` |
| C8 | `A0` | | | | | `A7` |
| C3 | `A0` (echo) | | | | | `A3` (echo) |
| C4 | none | none | none | none | none | `A7` (echo) |
| C5, C6, C7 | none | | | | | |

- Battery lights (15 published images: TP, TPC, MS60, RS60, RS100, ML100Bi, MA5R, MA5R Plus, C30R, MS15R) also write `A6`: `state` 1 not charging, 2 charging, 3 no battery answering (MS60 and RS60 only); none sends 0.
- So on the newer-effect (`F7`) lights the effect record is `A7`, not `A3` (RB-05), and it is a 9–13-byte, segmented reply (RB-08). A family that writes "none" leaves the Bluetooth chip's boot values in its records.
- Layouts differ too: every `A0` has brightness percent in `[1]` and K÷100 in `[2]`, but the tint and tenths bytes sit in different places, and MG full-colour lights report 16-bit RGB and xy values modulo 256.

#### ST-09 What a light writes after a command, and after a panel change, depends on the family
<!-- derives-from: docs/firmware/mcu/README.md#common-to-every-family @8501479613 -->
<!-- derives-from: docs/live/sl60iibi.md#who-writes-the-cache @2a544ff49c -->
<!-- derives-from: docs/live/sl60iibi.md#panel-changes @ca17acfc89 -->

- **Applies to:** `mcu:SH79F6442P|C1|C2|C3|C4|C5|C6|C7|C8`
- **Frames:** `reply:status-record`
- **Evidence:** [mcu/README.md — common to every family](../firmware/mcu/README.md#common-to-every-family), [sl60iibi.md — who writes the cache](../live/sl60iibi.md#who-writes-the-cache), [panel changes](../live/sl60iibi.md#panel-changes)

| Family | After a command | After a panel change |
|---|---|---|
| SH79F6442P | echo, then a report if the state changed (RB-03) | a report (RB-11) |
| C1, TP and TPC | a report of the current mode, twice; no echo | a report ≈ 2 s later |
| C1, others | a report of the current mode, twice; no echo | nothing |
| C2 | echo, then a report after the save delay | a report after the save delay |
| C8 | echo, then a report after the save delay | a report after the save delay |
| C3 | echo only | nothing |
| C4 | an `F7` echo only | nothing |
| C5, C6, C7 | nothing | nothing |

- `FE` never changes a record: where it is echoed at all, the echo is `AE`, which the Bluetooth chip drops.
- Consequence: a panel change is visible to polling only on the SH79F6442P lights, TP and TPC lights, C2 and C8. The echo-versus-report test of RB-03 holds only on the SH79F6442P.

#### ST-11 `F0` byte 4 selects a dimming curve the light keeps, and a command without a curve choice resets it to linear
<!-- derives-from: docs/firmware/mcu/README.md#dimming-curve-f0-byte-4 @5b688501eb -->
<!-- derives-from: docs/apk/commands.md#v2-frames-8-bytes @ca2f509936 -->
<!-- derives-from: docs/apk/state.md#what-each-action-writes-and-sends @d8bdb9cc67 -->
<!-- derives-from: docs/public-api/firmware-api.md#per-model-fields-of-the-product-api @e9711d73a1 -->

- **Applies to:** `mcu:C1|C3|C4|C5`
- **Frames:** `command:cct`, `command:fan`
- **Evidence:** [mcu/README.md — dimming curve](../firmware/mcu/README.md#dimming-curve-f0-byte-4), [commands.md — V2 frames](../apk/commands.md#v2-frames-8-bytes), [state.md — what each action writes](../apk/state.md#what-each-action-writes-and-sends), [firmware-api.md — per-model fields](../public-api/firmware-api.md#per-model-fields-of-the-product-api)
- 0 linear, 1 S-curve, 2 exponential, 3 logarithmic, the app's order; the light maps its brightness through the chosen curve (at 50 %: S 49.5 %, exponential 18 %, logarithmic 80 %). The value is stored and saved with the rest of the state, so every `F0` sets it.
- Not everywhere: LE Bi, DL, LA and LE200D lights ignore the byte (their curve comes only from the defaults, linear), ML40 lights use it only to cap brightness, the UL150Bi II applies it to colour temperature only, and the LP family (C2, C8) has no curve. **Applies to** names whole families; these members are the exceptions.
- TP and TPC lights default to exponential. The app sends the stored choice, 0 until the user picks one on the colour-temperature screen, which it offers where the catalogue's `dimmingCurveMode` is 1: <!-- counts:dimming_curve_lights -->75<!-- /counts --> of the mesh lights (<!-- counts:dimming_curve_catalogue -->86<!-- /counts --> products in the live catalogue, 85 in the app's bundled copy). So an `F0` from the app before a curve is picked turns a TP or TPC light's curve to linear.
- On SL RF lights a value above 3 (the app's `FF` in a fan command) also resets it to linear, and every curve there has a 1.5 % floor.

#### ST-10 The vendor app never reads a light's mode or levels; it keeps its own copy and replays it
<!-- derives-from: docs/apk/state.md#the-apps-model-of-a-lights-state @cee026bf36 -->
<!-- derives-from: docs/apk/commands.md#what-opening-more-settings-sends @4344962ce3 -->

- **Applies to:** `app`
- **Frames:** `command:gel`, `surface:register-control-mode`, `surface:register-smoothness`, `surface:register-motion-recognize`
- **Evidence:** [state.md — the app's model](../apk/state.md#the-apps-model-of-a-lights-state), [commands.md — what opening More settings sends](../apk/commands.md#what-opening-more-settings-sends)
- One brightness, and each mode's parameters, per light and per group. Switching mode screens sends nothing; the first edit in the new screen sends that mode's whole frame.
- Power-on sends the stored mode frame first, then `FE 00` twice 50 ms later, so the state arrives while the light is still off; power-off is `FE 01` twice. While the app believes a light is off, mode edits are stored and not sent; a fan pick and the control-mode, frequency and smoothness settings are sent regardless.
- A scene writes every mode's state into each light's copy, then sends each light one mode frame (if the scene has it on) and `FE` twice. Group controls send the group's own frame to the group address, offering only what every member supports.
- The app's copy is what it last stored, not what the light is: panel changes never reach it. Only two things from a light write it: a motorised accessory's angle readback, and a pixel light's `DF` switch report, which sets the power flag of every online non-pixel light in the project.
- Battery, versions and register reads update the screen only. Opening a light's More-settings screen, depending on the model's catalogue fields, reads the smoothness, control-mode and attachment-recognise registers, and re-sends the stored fan code if one was ever picked; the answers update that screen only, never the stored copy.

### Status records and readback

#### RB-01 A status request is answered by the Bluetooth chip from RAM, never by the MCU
<!-- derives-from: docs/firmware/bt-chip.md#3-vendor-receive-path-0x2ea0 @a2c498012c -->
<!-- derives-from: docs/firmware/bt-chip.md#4-fd-answered-locally-0x2f34 @cb5e886957 -->
<!-- derives-from: docs/live/sl60iibi.md#polling-under-load @923cc94eef -->

- **Applies to:** `bt`
- **Frames:** `command:status`, `reply:status-record`, `reply:battery`, `reply:bt-version`, `reply:mcu-version`
- **Evidence:** [bt-chip.md §3](../firmware/bt-chip.md#3-vendor-receive-path-0x2ea0), [§4](../firmware/bt-chip.md#4-fd-answered-locally-0x2f34), [sl60iibi.md — polling under load](../live/sl60iibi.md#polling-under-load)
- Consequence: polling cannot disturb the light, and the chip answers whether the light is on or off. A poll can only read what the MCU last wrote.

#### RB-02 Only the MCU writes a status record; the Bluetooth chip never copies a phone command into one
<!-- derives-from: docs/firmware/bt-chip.md#5-what-writes-the-status-records @4bfcd7473f -->
<!-- derives-from: docs/live/sl60iibi.md#who-writes-the-cache @2a544ff49c -->

- **Applies to:** `bt:LK8620`
- **Frames:** none
- **Evidence:** [bt-chip.md §5](../firmware/bt-chip.md#5-what-writes-the-status-records), [sl60iibi.md — who writes the cache](../live/sl60iibi.md#who-writes-the-cache)

#### RB-03 After each command it acts on, the MCU writes an echo of the command, then a report — but only if its state changed
<!-- derives-from: docs/live/sl60iibi.md#who-writes-the-cache @2a544ff49c -->
<!-- derives-from: docs/apk/commands.md#v2-frames-8-bytes @ca2f509936 -->

- **Applies to:** `mcu:SH79F6442P`
- **Frames:** `reply:status-record`
- **Evidence:** [sl60iibi.md — who writes the cache](../live/sl60iibi.md#who-writes-the-cache), [commands.md — V2 frames](../apk/commands.md#v2-frames-8-bytes)
- Its MCU (SH79F6442P) has no published firmware, so this rests on hardware alone.
- An echo reads back exactly what was sent, whatever the light did. A report has `ff ff` in bytes 4–5 and not `ff` in byte 6. That test holds for a command with `FF` in byte 6; the vendor app puts brightness tenths in byte 6 of an `F3` frame, so an echo of an app command can look like a report.

#### RB-04 A poll soon after a command returns the previous state, then the echo, then the report
<!-- derives-from: docs/live/sl60iibi.md#polling-around-a-command @ee982bf335 -->

- **Applies to:** `mcu:SH79F6442P`
- **Frames:** `reply:status-record`
- **Evidence:** [sl60iibi.md — polling around a command](../live/sl60iibi.md#polling-around-a-command)
- Consequence: a poll that races a command can undo it in the UI. Ignore replies to polls sent before, or within ~0.5 s after, the latest command to that light.

#### RB-05 The end byte selects a record; `A0` is the last colour-temperature state and `A3` the last effect
<!-- derives-from: docs/firmware/bt-chip.md#41-fd-01-record-read-0x2fbe @fa041b3fb6 -->
<!-- derives-from: docs/firmware/bt-chip.md#record-03-in-all-three-images @7a39cabf49 -->
<!-- derives-from: docs/live/sl60iibi.md#the-records @eb24704de8 -->

- **Applies to:** `bt`
- **Frames:** `command:status`, `reply:status-record`, `reply:battery`
- **Evidence:** [bt-chip.md §4.1](../firmware/bt-chip.md#41-fd-01-record-read-0x2fbe), [bt-chip.md §10](../firmware/bt-chip.md#record-03-in-all-three-images), [sl60iibi.md — the records](../live/sl60iibi.md#the-records)
- `A0` and `A3` each hold their own mode's last state: `A0` is frozen during an effect, `A3` after leaving it.
- That pair is the SH79F6442P's; which record holds which mode differs by family (ST-08) — `F7` lights put effects in `A7`.

#### RB-06 End byte `03` returns the MCU's most recent frame, and so, normally, the current mode
<!-- derives-from: docs/firmware/bt-chip.md#41-fd-01-record-read-0x2fbe @fa041b3fb6 -->
<!-- derives-from: docs/firmware/bt-chip.md#record-03-in-all-three-images @7a39cabf49 -->
<!-- derives-from: docs/apk/commands.md#what-the-app-never-reads-or-sends @857b8ea0ba -->
<!-- derives-from: docs/live/sl60iibi.md#the-records @eb24704de8 -->

- **Applies to:** `bt`
- **Frames:** `command:status`, `reply:status-record`, `reply:battery`
- **Evidence:** [bt-chip.md §4.1](../firmware/bt-chip.md#41-fd-01-record-read-0x2fbe), [§10](../firmware/bt-chip.md#record-03-in-all-three-images), [commands.md](../apk/commands.md#what-the-app-never-reads-or-sends), [sl60iibi.md — the records](../live/sl60iibi.md#the-records)
- "Most recent frame" is literal: after an `F4` gel it holds that gel's `A4` echo (RB-15), which is neither mode record.

#### RB-07 Any other end byte returns the previous reply again
<!-- derives-from: docs/firmware/bt-chip.md#41-fd-01-record-read-0x2fbe @fa041b3fb6 -->
<!-- derives-from: docs/live/sl60iibi.md#the-records @eb24704de8 -->

- **Applies to:** `bt:LK8620`
- **Frames:** `command:status`, `reply:status-record`
- **Evidence:** [bt-chip.md §4.1](../firmware/bt-chip.md#41-fd-01-record-read-0x2fbe), [sl60iibi.md — the records](../live/sl60iibi.md#the-records)
- A padded request is not an error: it is stale data from whatever was asked last.

#### RB-08 Records `A7`–`AA` are 9–13 bytes, so their replies are segmented, and resent for about five seconds when not acknowledged
<!-- derives-from: docs/firmware/bt-chip.md#41-fd-01-record-read-0x2fbe @fa041b3fb6 -->
<!-- derives-from: docs/live/sl60iibi.md#polling-around-a-command @ee982bf335 -->

- **Applies to:** `bt:LK8620`
- **Frames:** `reply:status-record`
- **Evidence:** [bt-chip.md §4.1](../firmware/bt-chip.md#41-fd-01-record-read-0x2fbe), [sl60iibi.md — polling around a command](../live/sl60iibi.md#polling-around-a-command)
- While resending, the light answers no other query.

#### RB-15 `F4` gel frames are echoed into record `A4`, which is the gel record
<!-- derives-from: docs/apk/commands.md#v2-frames-8-bytes @ca2f509936 -->
<!-- derives-from: docs/firmware/bt-chip.md#41-fd-01-record-read-0x2fbe @fa041b3fb6 -->
<!-- derives-from: docs/live/sl60iibi.md#gels @bb2e7793e0 -->

- **Applies to:** `mcu:SH79F6442P`
- **Frames:** `reply:status-record`
- **Evidence:** [commands.md](../apk/commands.md#v2-frames-8-bytes), [bt-chip.md §4.1](../firmware/bt-chip.md#41-fd-01-record-read-0x2fbe), [sl60iibi.md — gels](../live/sl60iibi.md#gels)
- On an SL60II Bi only the echo was written — no report followed — so the MCU parses `F4` but its state did not visibly change.

#### RB-10 No record carries power state on the tested MCU
<!-- derives-from: docs/firmware/bt-chip.md#5-what-writes-the-status-records @4bfcd7473f -->
<!-- derives-from: docs/firmware/mcu/c3.md#state-model @b08b85153d -->
<!-- derives-from: docs/live/sl60iibi.md#power @3b4db70d36 -->

- **Applies to:** `mcu:SH79F6442P`
- **Frames:** `command:power`, `reply:status-record`
- **Evidence:** [bt-chip.md §5](../firmware/bt-chip.md#5-what-writes-the-status-records), [mcu/c3.md — state model](../firmware/mcu/c3.md#state-model), [sl60iibi.md — power](../live/sl60iibi.md#power)
- Consequence: where power is sent with `FE`, it must be tracked from the commands sent. Off as brightness 0 (PW-07) is visible instead.

#### RB-11 Panel brightness changes reach the records, and are visible only by polling
<!-- derives-from: docs/firmware/bt-chip.md#5-what-writes-the-status-records @4bfcd7473f -->
<!-- derives-from: docs/live/sl200iiibi.md#re-reading @67470f7714 -->
<!-- derives-from: docs/live/sl60iibi.md#panel-changes @ca17acfc89 -->

- **Applies to:** `mcu:SH79F6442P`
- **Frames:** `reply:status-record`
- **Evidence:** [bt-chip.md §5](../firmware/bt-chip.md#5-what-writes-the-status-records), [sl200iiibi.md — re reading](../live/sl200iiibi.md#re-reading), [sl60iibi.md — panel changes](../live/sl60iibi.md#panel-changes)

#### RB-16 Panel colour-temperature changes reach the records
<!-- derives-from: docs/live/sl60iibi.md#panel-changes @ca17acfc89 -->
<!-- derives-from: docs/live/sl200iiibi.md#re-reading @67470f7714 -->

- **Applies to:** `model:003A`
- **Frames:** `reply:status-record`
- **Evidence:** [sl60iibi.md — panel changes](../live/sl60iibi.md#panel-changes), [sl200iiibi.md — re reading](../live/sl200iiibi.md#re-reading)
- Not on an SL200III Bi, whose record does not follow a panel colour-temperature change: it showed a fixed `0x38` (5600 K) across panel changes, stale or constant — the captures cannot tell. Hence its colour-temperature polling defaults off.

#### RB-12 Some MCUs never write their state into a record
<!-- derives-from: docs/firmware/mcu/README.md#audit-what-each-published-image-does-with-a-command-received-while-off @e51e72ff40 -->
<!-- derives-from: docs/firmware/mcu/README.md#common-to-every-family @8501479613 -->
<!-- derives-from: docs/firmware/mcu/c4.md#reports @51a30c636b -->

- **Applies to:** `mcu:C4|C5|C6|C7`
- **Frames:** none
- **Evidence:** [mcu/README.md](../firmware/mcu/README.md#audit-what-each-published-image-does-with-a-command-received-while-off), [common to every family](../firmware/mcu/README.md#common-to-every-family), [C4 — reports](../firmware/mcu/c4.md#reports)
- The Bluetooth chip's records keep their boot values; the one exception is an SL RF light's `A7`, which echoes the last `F7` as sent (ST-08).
- C4 and C6 do answer `FC` register reads from live values; that is a register answer (`AC`), not a record.

#### RB-13 Sustained polling and commands do not corrupt readback
<!-- derives-from: docs/live/sl60iibi.md#polling-under-load @923cc94eef -->

- **Applies to:** `mcu:SH79F6442P`
- **Frames:** none
- **Evidence:** [sl60iibi.md — polling under load](../live/sl60iibi.md#polling-under-load)
- A result about load, with no firmware counterpart; see the live record.

#### RB-14 Rapid effect changes can glue status frames into one oversized reply and stall readback for about five seconds
<!-- derives-from: docs/live/sl60iibi.md#rapid-effect-changes-stall-effect-readback @81ea6d0a38 -->

- **Applies to:** `mcu:SH79F6442P`
- **Frames:** `reply:status-record`
- **Evidence:** [sl60iibi.md — rapid effect changes stall effect readback](../live/sl60iibi.md#rapid-effect-changes-stall-effect-readback)
- Consequence: a timeout soon after a command means "unknown, keep the last value", not "the light went offline".

### Power

#### PW-01 `FE 00` turns a light on and `FE 01` turns it off; the app sends each twice
<!-- derives-from: docs/apk/commands.md#v2-frames-8-bytes @ca2f509936 -->
<!-- derives-from: docs/live/sl60iibi.md#power @3b4db70d36 -->
<!-- derives-from: docs/firmware/mcu/README.md#common-to-every-family @8501479613 -->
<!-- derives-from: docs/firmware/mcu/c6.md @5f81c80530 -->
<!-- derives-from: docs/firmware/mcu/c7.md @6610e2f8b5 -->

- **Applies to:** `all`
- **Frames:** `command:power`
- **Evidence:** [commands.md](../apk/commands.md#v2-frames-8-bytes), [sl60iibi.md — power](../live/sl60iibi.md#power), [mcu/README.md — common to every family](../firmware/mcu/README.md#common-to-every-family), [C6](../firmware/mcu/c6.md), [C7](../firmware/mcu/c7.md)
- On power-on the app sends the stored mode frame first, 50 ms before the two `FE 00` (ST-10).
- **Applies to** is `all` because the frame is the app's for every model; the exceptions below are the members the firmware shows otherwise, which the grammar cannot exclude.
- Not on the LT1, which has no `FE` handler, nor the EC7B, which ignores the flag (ST-05). An RS100Bi or RS100R that booted off cannot be lit by `FE 00` (ST-05), and on a UL150Bi II `FE 00` does not restore a brightness zeroed by a saved `FE 01` (PW-06).

#### PW-02 The standard Generic OnOff model is not connected to the light
<!-- derives-from: docs/firmware/bt-chip.md#2-mesh-models @79a0559097 -->
<!-- derives-from: docs/live/sl60iibi.md#power @3b4db70d36 -->
<!-- derives-from: docs/live/sl200iiibi.md#standard-sig-models @12b9dfc564 -->

- **Applies to:** `bt`
- **Frames:** none
- **Evidence:** [bt-chip.md §2](../firmware/bt-chip.md#2-mesh-models), [sl60iibi.md — power](../live/sl60iibi.md#power), [sl200iiibi.md — standard SIG models](../live/sl200iiibi.md#standard-sig-models)
- The standard models are in the composition data, but only the vendor opcode drives the light.
- The OnOff server keeps a state of its own: it answers `01` whether the light is on or off, and a Generic OnOff Set changes what the standard models report (Set OFF also reads back lightness 0) and nothing on the light.

#### PW-05 What a command received while off does depends on the MCU family
<!-- derives-from: docs/firmware/mcu/README.md#audit-what-each-published-image-does-with-a-command-received-while-off @e51e72ff40 -->

- **Applies to:** `mcu:C1|C2|C3|C4|C5|C8`
- **Frames:** `command:power`, `command:cct`, `command:effect`, `surface:effect-colour-block`, `command:gel`, `command:hsi`, `command:rgb`, `command:rgbw`, `command:xy`, `surface:register-control-mode`, `surface:register-smoothness`, `surface:register-motion-recognize`, `surface:register-selfie-cct`
- **Evidence:** [mcu/README.md](../firmware/mcu/README.md#audit-what-each-published-image-does-with-a-command-received-while-off)
- Turns the light on: every mode command on C1 except the selfie register write; every mode command and every `FC` write on C4; `F0` and `F7` on the LP800Bi (C8), which any panel event also turns on, and whose IR remote code (by inference, its power key) toggles it. Stored, light stays off: C2 and C5 (a key or knob on an OP light turns it on). Lit but still off internally: C3 (PW-06).
- Consequence: where off is sent with `FE 01`, a command sent while the light is meant to be off may light it; the integration follows the family where it is known and holds the command otherwise ([polling.md — controls used while the light is off](polling.md#controls-used-while-the-light-is-off)). Off as brightness 0 (PW-07) avoids the question for frames that carry a brightness.

#### PW-06 On a UL150Bi II, a command while off breaks the next power-off and power-on
<!-- derives-from: docs/firmware/mcu/c3.md#ul150bi-ii-v102 @e442efdd94 -->

- **Applies to:** `mcu:C3`
- **Frames:** none
- **Evidence:** [mcu/c3.md](../firmware/mcu/c3.md#ul150bi-ii-v102)

#### PW-07 Brightness 0 works as off, and the next non-zero brightness restores the light
<!-- derives-from: docs/live/sl60iibi.md#brightness-0-as-off @906413766c -->
<!-- derives-from: docs/firmware/mcu/README.md#brightness-0-in-each-mode @04825f6c9a -->
<!-- derives-from: docs/firmware/mcu/c1.md#brightness-0-and-the-selfie-register @95fc087330 -->
<!-- derives-from: docs/firmware/mcu/c2.md#brightness-0 @ee6527773c -->
<!-- derives-from: docs/firmware/mcu/c3.md#brightness-0 @fef95c80f2 -->
<!-- derives-from: docs/firmware/mcu/c4.md#brightness-0 @c6e0221436 -->

- **Applies to:** `mcu:SH79F6442P|C1|C2|C3|C4|C5|C8`
- **Frames:** `command:cct`, `command:effect`, `surface:effect-colour-block`, `command:gel`, `command:hsi`, `command:power`, `command:rgb`, `command:rgbw`, `command:xy`, `reply:status-record`, `surface:register-selfie-cct`
- **Evidence:** [sl60iibi.md — brightness 0 as off](../live/sl60iibi.md#brightness-0-as-off) (live); [mcu/README.md — brightness 0 in each mode](../firmware/mcu/README.md#brightness-0-in-each-mode), [C1](../firmware/mcu/c1.md#brightness-0-and-the-selfie-register), [C2](../firmware/mcu/c2.md#brightness-0), [C3](../firmware/mcu/c3.md#brightness-0), [C4](../firmware/mcu/c4.md#brightness-0) (firmware)
- **SH79F6442P, tested live** (SL60II Bi, `F0` and `F3`): a colour-temperature or effect command at 0 % reports brightness 0 in record `03` (keeping the effect), and the next non-zero command reports that brightness again.
- **Published firmware, read from code:** every mode command a family handles takes 0 % as 0 (no handler has a lower bound) and drives the output to 0; every floor that lifts low levels applies only to a non-zero level. This covers the colour modes: HSI, RGB, RGBW, gel and xy on the C1 full-colour images, LP400R/600R/1200R (C2), SL RF (C4) and OP200R (C5, output inferred), and the selfie register on the images that handle it (C1: ML40Bi, ML40R, MA5R, MA5R Plus, ML100Bi). The next non-zero command lights the light again; a mode frame carries its full parameter set, so nothing else is lost.
- The power state is what the same command does at any brightness (PW-05): C1, C4 and C8 mode commands leave the light on at 0; C2, C3 and C5 leave the power state as it was. **The selfie register never turns a light on**, and keeps a brightness of its own, apart from every other mode's.
- Off needs the tenths byte 0 as well where a light adds it (MG-style C1 images, SL RF, OP): 0 % with tenths 1–9 is 1–9 ‰, lit.
- Unlike `FE` off, 0 % is saved: after a power cut the light comes back on but dark (ST-05, ST-06); TP and TPC save it only about 6 min after the last change.
- Visible to a poll only where the family writes a record after the command (RB-10, RB-11, ST-09): C1 except xy, C2 (LP400R gel only as the echo), C3 (the echo), C8; on C4 only an effect (the `A7` echo); never on C5.
- **Where it still rests on nothing:** a light whose MCU firmware is neither published nor tested — any model outside [mcu-families.json](../firmware/mcu-families.json), colour lights among them. On the tested lights, any frame but `F0` and `F3` at 0 %. Inferred rather than read: what each effect pattern draws at level 0, the output of ML40Bi, ML40R and OP200R, and what SL RF's driver board shows for a zero frame.

### Effects and gels

#### FX-01 Each model has its own effect symbols; on the older frame the symbol is the catalogue id minus one
<!-- derives-from: docs/apk/commands.md#v2-frames-8-bytes @ca2f509936 -->
<!-- derives-from: docs/live/sl60iibi.md#effects @7b0ae7eccf -->
<!-- derives-from: docs/apk/commands.md#f7-parameters-per-sub-type @37a0598748 -->
<!-- derives-from: docs/apk/commands.md#catalogue-code-tables @4350935c50 -->
<!-- derives-from: docs/firmware/mcu/c1.md#ml100r-the-f7-selectors-it-takes @4eaa28dee4 -->

- **Applies to:** `effect:F3|F7`
- **Frames:** `command:effect`
- **Evidence:** [commands.md](../apk/commands.md#v2-frames-8-bytes), [sl60iibi.md — effects](../live/sl60iibi.md#effects), [`F7` parameters per sub-type](../apk/commands.md#f7-parameters-per-sub-type), [catalogue code tables](../apk/commands.md#catalogue-code-tables), [ML100R](../firmware/mcu/c1.md#ml100r-the-f7-selectors-it-takes)
- The catalogue lists each model's effects by id, and the two frames number them differently (catalogue code tables).
- On the newer frame the app applies the same offset: the effect screen turns each catalogue id into `getName() - 1`, the `FxSymbolType` that picks the `F7` builder, and the builder writes its own sub-type, which is not the symbol. The firmware agrees: the ML100R's catalogue lists ids 4–17, whose symbols 3–16 map to sub-types 0–13, exactly the selectors its `F7` handler takes.

#### FX-02 Of the published MCU images, only the UL150Bi II acts on the older `F3` frame
<!-- derives-from: docs/firmware/mcu/README.md#audit-what-each-published-image-does-with-a-command-received-while-off @e51e72ff40 -->

- **Applies to:** `mcu:C1|C2|C3|C4|C5|C6|C7|C8`
- **Frames:** none
- **Evidence:** [mcu/README.md](../firmware/mcu/README.md#audit-what-each-published-image-does-with-a-command-received-while-off)
- The SL RF images dispatch `F3` to a handler that does nothing; they take effects on `F7`.
- Every other model with a published image is on `F7` in the capability table; the table's other `F3` models are ones whose MCU firmware is not published, such as the SL60II Bi.

#### FX-03 An unknown symbol sent from colour-temperature mode starts the stored effect
<!-- derives-from: docs/live/sl60iibi.md#effects @7b0ae7eccf -->

- **Applies to:** `effect:F3, mcu:SH79F6442P`
- **Frames:** `command:effect`
- **Evidence:** [sl60iibi.md — effects](../live/sl60iibi.md#effects)
- It is not ignored, so an effect list for an unknown model is not a safe superset.

#### FX-04 Effect speed is not bounded per effect: a speed past an effect's gears selects another effect
<!-- derives-from: docs/live/sl60iibi.md#effects @7b0ae7eccf -->

- **Applies to:** `effect:F3, mcu:SH79F6442P`
- **Frames:** `command:effect`
- **Evidence:** [sl60iibi.md — effects](../live/sl60iibi.md#effects)
- `(symbol, speed)` indexes one flat table of every effect's gears, in catalogue order. Consequence: send at most the catalogue's `gear − 1`.

#### FX-05 The running effect, its gear and its brightness can be read back
<!-- derives-from: docs/firmware/bt-chip.md#5-what-writes-the-status-records @4bfcd7473f -->
<!-- derives-from: docs/live/sl60iibi.md#the-records @eb24704de8 -->
<!-- derives-from: docs/live/sl60iibi.md#panel-changes @ca17acfc89 -->

- **Applies to:** `effect:F3, mcu:SH79F6442P`
- **Frames:** `reply:status-record`
- **Evidence:** [bt-chip.md §5](../firmware/bt-chip.md#5-what-writes-the-status-records), [sl60iibi.md — the records](../live/sl60iibi.md#the-records), [panel changes](../live/sl60iibi.md#panel-changes)
- `A3` gives symbol, gear and brightness, for commands and for panel changes; `03` says whether an effect is running (RB-06). The published `F7` images never write `A3`: their effect record is `A7` (ST-08).

#### GL-01 An SL60II Bi ignores `F8` gel frames entirely
<!-- derives-from: docs/apk/commands.md#v3-frames-variable-length @13871f656d -->
<!-- derives-from: docs/live/sl60iibi.md#gels @bb2e7793e0 -->

- **Applies to:** `mcu:SH79F6442P`
- **Frames:** none
- **Evidence:** [commands.md](../apk/commands.md#v3-frames-variable-length), [sl60iibi.md — gels](../live/sl60iibi.md#gels)
- No echo and no report follows either `F8` form. The catalogue gives this model no gel mode, so Home Assistant offers it no gel control; the frames were sent by the test harness only. `F4` is echoed (RB-15).

#### GL-02 A gel frame names a gel by `sortNum`; the colours live in the light
<!-- derives-from: docs/apk/commands.md#v3-frames-variable-length @13871f656d -->
<!-- derives-from: docs/firmware/mcu/c1.md#gels-tp2r-v139 @f63de2d133 -->
<!-- derives-from: docs/firmware/mcu/c1.md#mg1200r-full-colour @a1f5f59ebb -->
<!-- derives-from: docs/public-api/firmware-api.md#the-colour-chip-catalogue @7ba3b4b044 -->

- **Applies to:** `model:002A|002B|0045`
- **Frames:** `command:gel`
- **Evidence:** [commands.md](../apk/commands.md#v3-frames-variable-length), [mcu/c1.md — gels](../firmware/mcu/c1.md#gels-tp2r-v139), [MG1200R](../firmware/mcu/c1.md#mg1200r-full-colour), [firmware-api.md — the colour-chip catalogue](../public-api/firmware-api.md#the-colour-chip-catalogue)
- The app sends the gel's `sortNum`, and the MCU indexes its own per-brand table with it: entry *i* of each table carries the printed number of the catalogue's `colorChipVersion` 1 gel (the app's V2, the 8-byte `F8`) with `sortNum` *i* — all <!-- counts:gels_v1_r_gel -->119<!-- /counts --> R-GEL (brand 0), and <!-- counts:gels_v1_l_gel -->195<!-- /counts --> of the 196 L-GEL (brand 1) entries, the exception being entry 141 (`"604"`), a `sortNum` the catalogue does not list. The handler rejects a number past its brand's table.
- Each entry holds the gel's CIE xy over a 3200 K and over a 5600 K source; the base byte picks one, and the light renders it through its own xy output. For the one entry compared, brand 0 entry 0 (`"02"`), the app's swatch `hexString` is xy (0.376, 0.367), the table's 5600 K pair (0.375, 0.367).
- So no colour crosses the mesh, and the same gel number gives a light-specific rendering of the same target.
- This is the 8-byte form. The MG1200R (`colorChipVersion` 2, the 10-byte `F8`) ignores the frame's 16-bit number and names the gel by its sub-brand and 1-byte number, kept per brand ([mcu/c1.md — MG1200R](../firmware/mcu/c1.md#mg1200r-full-colour)).

### Versions

#### VR-01 `FD 02` returns the Bluetooth firmware version, compiled into the image
<!-- derives-from: docs/firmware/bt-chip.md#42-fd-02-ble-version-0x3016 @3632f65502 -->
<!-- derives-from: docs/firmware/bt-chip.md#the-variant-byte @a8f98e357d -->
<!-- derives-from: docs/apk/commands.md#af-20-bt-version-and-pa-value @c9dec5a2b7 -->
<!-- derives-from: docs/apk/mesh.md#advertisements-the-app-reads @899946890b -->
<!-- derives-from: docs/firmware/bt-chip.md#8-advertising-0x2d94 @79fe2fa3b5 -->
<!-- derives-from: docs/public-api/firmware-api.md#trap-supportradioids-is-filtered-to-your-request @c3dfcaca0c -->
<!-- derives-from: docs/live/sl60iibi.md#versions @5d692440ef -->
<!-- derives-from: docs/live/sl200iiibi.md#versions @ed298fadc5 -->

- **Applies to:** `bt`
- **Frames:** `command:status`, `reply:bt-version`
- **Evidence:** [bt-chip.md §4.2](../firmware/bt-chip.md#42-fd-02-ble-version-0x3016), [§10](../firmware/bt-chip.md#the-variant-byte), [§8](../firmware/bt-chip.md#8-advertising-0x2d94), [commands.md](../apk/commands.md#af-20-bt-version-and-pa-value), [mesh.md — advertisements](../apk/mesh.md#advertisements-the-app-reads), [firmware-api.md](../public-api/firmware-api.md#trap-supportradioids-is-filtered-to-your-request), [sl60iibi.md — versions](../live/sl60iibi.md#versions), [sl200iiibi.md — versions](../live/sl200iiibi.md#versions)
- `0x66` on LK8620 and LK8720 v66, `0x67` on LK8728B v67; an SL200III Bi read `0x42` before the stock v66 image was flashed onto it.
- The byte after it is the image's variant: `FF` on LK8620, which the app reads as 0, then 1 on LK8720 and 3 on LK8728B. It is one value under three names: the app's PA (from this reply, and from `md[17]` of the advert, which is the advert's variant byte), and the firmware API's `paVersion` (0, 1, 3), by which the app matches a Bluetooth image to a light.

#### VR-02 `FD 03` returns the MCU version block the Bluetooth chip holds
<!-- derives-from: docs/firmware/bt-chip.md#43-fd-03-mcu-version-0x2f44-and-the-block-at-0x84b15c @f507be84a8 -->
<!-- derives-from: docs/firmware/bt-chip.md#anchors @3fd0839318 -->
<!-- derives-from: docs/firmware/bt-chip.md#12-open-questions @bc4de12474 -->
<!-- derives-from: docs/live/sl60iibi.md#versions @5d692440ef -->
<!-- derives-from: docs/live/sl200iiibi.md#versions @ed298fadc5 -->
<!-- derives-from: docs/firmware/mcu/c4.md#reports @51a30c636b -->

- **Applies to:** `bt`
- **Frames:** `command:status`, `reply:mcu-version`
- **Evidence:** [bt-chip.md §4.3](../firmware/bt-chip.md#43-fd-03-mcu-version-0x2f44-and-the-block-at-0x84b15c), [§10 anchors](../firmware/bt-chip.md#anchors), [§12](../firmware/bt-chip.md#12-open-questions), [sl60iibi.md — versions](../live/sl60iibi.md#versions), [sl200iiibi.md — versions](../live/sl200iiibi.md#versions), [C4 — reports](../firmware/mcu/c4.md#reports)
- The block comes from flash at boot or a ROM default, and the MCU's UART `AD` frame overwrites it. With the ROM default and no `AD`, the reply is `AF 30 00 00 00 FF FF`. The code was read on LK8620; the LK8720 and LK8728B images have the same `FD 03` handler, relocated on LK8720 and at the same address on LK8728B ([§10 anchors](../firmware/bt-chip.md#anchors)).
- An SL RF MCU (on LK8720) answers with `AD 00 B6 00 FF FF` (SL300 RF: `B5`), which copies the chip's own request bytes, so `FD 03` reads `00 FF FF` — shown as 2.55 — whatever its firmware version.
- Both tested lights answer `ff ff ff`, not the ROM default's `00 00 00`. That needs either a valid block in flash, which no Bluetooth image writes, or an MCU `AD` frame carrying `FF` bytes; the captures cannot tell which, so on those lights the block says nothing about the MCU's version.

### Transport and acknowledgement

#### TR-01 The Bluetooth chip forwards every vendor frame except `FD` to the MCU unchanged, without checking its CRC
<!-- derives-from: docs/firmware/bt-chip.md#3-vendor-receive-path-0x2ea0 @a2c498012c -->

- **Applies to:** `bt`
- **Frames:** none
- **Evidence:** [bt-chip.md §3](../firmware/bt-chip.md#3-vendor-receive-path-0x2ea0)
- `FD` is answered by the chip itself (RB-01). An `FC` frame goes to the MCU unchanged too, after the chip notes its requester (TR-05).

#### TR-02 Each reply is sent once, and an 8-byte reply never repeats
<!-- derives-from: docs/firmware/bt-chip.md#4-fd-answered-locally-0x2f34 @cb5e886957 -->
<!-- derives-from: docs/live/sl60iibi.md#polling-around-a-command @ee982bf335 -->

- **Applies to:** `bt`
- **Frames:** `reply:status-record`, `surface:status-ack`
- **Evidence:** [bt-chip.md §4](../firmware/bt-chip.md#4-fd-answered-locally-0x2f34), [sl60iibi.md — polling around a command](../live/sl60iibi.md#polling-around-a-command)
- Segmented replies are the exception; see RB-08.

#### TR-03 `B0` and `E0` belong to the UART; the phone never sees `B0` and never needs to send `E0`
<!-- derives-from: docs/firmware/bt-chip.md#6-the-uart-link @9dc8a9036c -->
<!-- derives-from: docs/firmware/mcu/c3.md#ul150bi-ii-v102 @e442efdd94 -->
<!-- derives-from: docs/apk/commands.md#what-the-app-never-reads-or-sends @857b8ea0ba -->
<!-- derives-from: docs/live/sl60iibi.md#polling-around-a-command @ee982bf335 -->
<!-- derives-from: docs/firmware/mcu/c7.md @6610e2f8b5 -->

- **Applies to:** `bt`
- **Frames:** `surface:status-ack`
- **Evidence:** [bt-chip.md §6](../firmware/bt-chip.md#6-the-uart-link), [mcu/c3.md](../firmware/mcu/c3.md#ul150bi-ii-v102), [commands.md](../apk/commands.md#what-the-app-never-reads-or-sends), [sl60iibi.md — polling around a command](../live/sl60iibi.md#polling-around-a-command), [C7](../firmware/mcu/c7.md)
- `B0` is not a panel-change notification; panel changes reach the phone only through the records (RB-11).
- At boot the chip polls `FD 00` at 9600 and, after 40 unanswered polls, cycles 115 200, 250 000 and 9600 until the MCU sends `B0 A2`; the polling itself stops at the MCU's `AD`. Nothing is kept, so every boot starts again at 9600 ([bt-chip.md §6](../firmware/bt-chip.md#6-the-uart-link)). An MCU need not use 9600 (the LT1 runs at 115 200).

#### TR-04 The Bluetooth chip resends a forwarded frame to the MCU once, unless the MCU answers `B0 A5`
<!-- derives-from: docs/firmware/bt-chip.md#forwarding-and-the-one-retry-to-the-mcu @8f23d61070 -->

- **Applies to:** `bt:LK8620`
- **Frames:** none
- **Evidence:** [bt-chip.md §3](../firmware/bt-chip.md#forwarding-and-the-one-retry-to-the-mcu)

#### TR-05 Register frames (`FC`) are answered with `AC`, routed back to the requester only
<!-- derives-from: docs/firmware/bt-chip.md#fc-0x2f92 @9a23fd71fb -->
<!-- derives-from: docs/apk/commands.md#register-protocol-0xfc--0xac @cf90c2a7d6 -->

- **Applies to:** `bt`
- **Frames:** none
- **Evidence:** [bt-chip.md §3](../firmware/bt-chip.md#fc-0x2f92), [commands.md](../apk/commands.md#register-protocol-0xfc--0xac)

#### TR-07 A light without the register does not answer a register read
<!-- derives-from: docs/live/sl60iibi.md#register-reads @eb6429307f -->

- **Applies to:** `model:003A`
- **Frames:** none
- **Evidence:** [sl60iibi.md — register reads](../live/sl60iibi.md#register-reads)
- No `AC` comes back, so a register read to a model that lacks the register times out.

## Using it from this library
<!-- derives-from: src/godox_mesh_bt/controller.py::GodoxController.request_status @fa6449ab5c -->
<!-- derives-from: src/godox_mesh_bt/controller.py::GodoxController.send_status_probe @011e8e78d8 -->
<!-- derives-from: src/godox_mesh_bt/controller.py::GodoxController._handle_response @728dedbff7 -->
<!-- derives-from: src/godox_mesh_bt/protocol.py::StatusResponse.is_report @cf00567567 -->

```python
from godox_mesh_bt import GodoxController, StatusTimeout
from godox_mesh_bt.protocol import RECORD_CURRENT

async with GodoxController(address, "mesh_state.json") as light:
    await light.set_params(brightness=80, cct=4000)
    await light.set_effect(4, brightness=60)
    try:
        status = await light.request_status(record=RECORD_CURRENT)
    except StatusTimeout:
        status = None      # the node was not reached
```

A status reply is accepted only from the node asked and only for the record
asked; a battery or version reply only from the node asked.
`StatusResponse.is_report` applies RB-03's echo-versus-report test, which holds
on the SH79F6442P only (ST-09). The library neither acknowledges nor
reassembles segmented replies (RB-08).
`godox_mesh_bt.research.live_probe` holds the experiments behind the live records.

