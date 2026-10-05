# The main MCU

Every Godox mesh light has two processors: the Telink Bluetooth chip
([bt-chip.md](../bt-chip.md)) and a main MCU that runs the LEDs, the panel and the
fan. The Bluetooth chip forwards vendor frames to the MCU over a UART and
answers status requests from what the MCU sends back, so **how a light behaves
— what it clamps, what it reports, how it treats a command while off — is the
MCU's doing**, and it differs by model.

This document is firmware evidence: **everything in it was read from code,
not tested**. For what particular lights did, see [../../live/](../../live/).

## Which MCU is in which light

| Light | MCU | Architecture | Firmware available | Identified by |
|---|---|---|---|---|
| SL60II Bi (003A) | Sinowealth SH79F6442P | 8-bit 8051 | **no** | board, by its owner |
| SL200III Bi (003F) | Sinowealth SH79F6442P | 8-bit 8051 | **no** | board, by its owner |
| UL150Bi II | GigaDevice GD32F305VET6 | Cortex-M4 | yes, `V1.02` | board, by its owner |
| the 62 other published images | Cortex-M (GD32 and similar) | ARM Thumb | yes | vector table |

The two lights tested live run an MCU whose firmware Godox does not publish,
and it is a different architecture from every published image. **Nothing in the
published corpus can confirm or rule out behaviour on those two lights**; for
them, the live records are the only evidence.

## The corpus

The 59 MCU images Godox's firmware API served to the product catalogue on
2026-09-07 (`EC7B` among them), plus four loose images (`ML80BiV105`,
`SL200RF_V113`, `SL300RF_V113`, and `V1.02` for the UL150Bi II). The API also
serves an image for `00C9` (TimoLink BT), a radioId outside the catalogue; it
was not downloaded or audited
([firmware-api.md](../../public-api/firmware-api.md#the-definitive-sweep)).
The 59 served images are listed by product in
[../inventory.md](../inventory.md),
with their SHA-256s in
[ir/firmware-measurements.json](../../../ir/firmware-measurements.json);
the four loose images are in neither. They are fetched as described in
[firmware-api.md](../../public-api/firmware-api.md). None loads at
`0x08000000`: each sits behind a bootloader and loads at the one base where its
reset vector lands on Keil's reset stub — `0x08004000` (20 images),
`0x08005000` (ML100R), `0x08007000` (UL150Bi II), `0x08008000` (16),
`0x08009000` (OP120Bi, OP200Bi), `0x0800C000` (17) or `0x08010000` (the six TP
and TPC images); tools/mcu_audit/ finds it. Addresses below are at the named
image's base; disassemble with
capstone in Thumb mode.

Several are byte-identical: TP2R = TP4R = TP8R; TPC2R = TPC4R = TPC8R;
LA300R = LA150R = LA200R; ML80Bi = ML80BiV105; SL200_RF = SL200RF_V113;
SL300_RF = SL300RF_V113.

## Audit: what each published image does with a command received while off

Every Cortex-M image was checked for what `FE` saves, how `F0`/`F3` behave
while the light is off, and where the report's brightness byte comes from. Images were clustered by normalised fingerprints of their `FE`,
`F0` and report-builder code; one representative per cluster was traced
instruction by instruction, and every member was checked semantically or by
fingerprint. The whole state model behind these rows is under
[State model](#state-model).

| Cluster | Images | Power handling | Command while off | Report |
|---|---|---|---|---|
| C1 | 46: 45 served images plus the loose `ML80BiV105` copy (TP, TPC, MG, LA, MS, MA, RS, M300R, ML, C30R, LE, DL, MG4K/6K, MS15R, ParTrix_S) | `FE` writes a power flag only and saves nothing; the flag is never persisted, but the rest of the state is, on a debounce | every mode command (`F0 F1 F2 F7 F8 F9 FA`, as dispatched) **turns the light on** | a report of the current mode built from live state, sent twice; no echo; panel changes reported only by TP and TPC |
| C2 | 6 (LP400/600/1200 Bi and R) | `FE 01` sets an off bit and clears an effect-run bit, `FE 00` the reverse; brightness kept. The 25 % brightness clamp is **dead code**: it is gated on a flag nothing sets | stored; the light **stays off** | echo of the command, then a report of the current mode from live state after the save debounce |
| C8 | LP800Bi | `FE` sets and clears flag bits as in C2; brightness kept; the off bit is not saved | `F0` and `F7` clear the off bit: they **turn the light on** (so does any panel event) | echo of the command (`A0`, `A7`; `FE` → `AE`), then, as C2, a report of the current mode from live state after the save debounce; panel changes reported the same way |
| C3 | UL150Bi II | `FE 01` saves and zeroes brightness, `FE 00` restores it (above) | lit at the new value, but still "off" internally | echo of the command; live state only in reply to the Bluetooth chip's own `FD 01` |
| C4 | SL200_RF, SL300_RF (and V113) | `FE` sets an off byte (refused while an identify/blink state is set); every colour or effect command and every `FC` write clears it | every colour or effect command (`F0 F1 F2 F7 F8 F9 FA`) and every `FC` write turns the light on; `F3` is dispatched to a no-op | only the `F7` echo (`A7`), `FC` register replies (live) and the `AD` version; no state report |
| C5 | OP120Bi, OP200Bi, OP200R | `FE` sets a flag; `FE 00` also re-arms the effect run flags | stored; the light stays off. Any panel key or knob turns it on | **never reports state** — only `B0` control frames and the `AD` version |
| C6 | EC7B AD00-02 | `FE` stores a flag that nothing reads | no `F0`–`FB` handler | `AC` parameter frames, `AD`, `B0`; no records |
| C7 | LT1 | no `FE` handler; power is local | UART input is discarded while off; handles `FC`/`BB` pixel frames, `CC 50`, `FD 00` and `E0` | `AD`, `AC`, `BB`, `DF`, `C1`; no records |

Representatives traced in full: TP2R, LE300Bi and MG1200R (C1), LP400Bi and
LP400R (C2), UL150Bi II (C3), SL200_RF (C4), OP120Bi and OP200R (C5), EC7B
(C6), LT1 (C7), LP800Bi (C8). C1
anchors, LE300Bi: dispatcher `0x08008c14` (switch at `0x08008c4e`); `FE`
`0x08008cd2` (`PWR = 1 & ~b1`, no save); `F0` sets `PWR = 1` and brightness
×10; the `A0` builder `0x0800888c` divides the brightness variable by 10
(`0x080088ea`). C2 anchors, LP400Bi: `FE` `0x08012610`, `F0` `0x080124f8`,
report `0x08013e94` reading `0x20000064`.

ML80Bi and MG6K are C1 by hand reading only ([C1](c1.md)): their `FE`, `F0`
and `A0`-builder fingerprints match no other image, and the mechanical C1 check
(`tools/mcu_audit/audit.py verify`) finds their power flag and `F0` store but
not their state variable. They were not traced in full.

**Other findings from the audit:**

- **`F3` is almost never acted on.** Only the UL150Bi II and the SL RF images
  dispatch it, and in the SL RF images it does nothing (`0x080250e0` →
  `0x080251e0` → `0x080252ce` → exit), so only the UL150Bi II acts on it. The
  SL RF images handle effects on `F7` (14 selectors). Of the other 58 images,
  EC7B (C6) and LT1 (C7) have no `F3` or `F7` handler (LT1 plays stored pixel
  effects chosen by `FC`/`BB` frames), and the remaining 56 (C1, C2, C8 and C5)
  handle effects only on `F7`, the newer effect frame.
- **OP lights cannot be read back.** Their MCU never sends a record to the
  Bluetooth chip, so the chip's records hold only boot values. Nor do C4
  (except the `A7` echo of `F7`), C6 or C7.

**Limits.** The C1 "power flag is never saved" result rests on the traced
handlers, hand-read power-flag readers and writers in six images, and every
C1 report builder reading the variable directly; access through struct
pointers could be missed. Member checks match the relevant functions, not whole
images. The C1 "panel changes are not reported" result for the 40 non-TP
images was extended beyond literal bases by an escape analysis (every literal
load of an address from the UART-state base up to the counter, followed into
callees three levels deep with the argument register tracked; see
[C1](c1.md#how-far-each-c1-result-reaches)).

The dispatch, fingerprint, semantic and byte-identity checks are reproduced by
[tools/mcu_audit/](../../../tools/mcu_audit/README.md), which also checks
[mcu-families.json](../mcu-families.json) against the images.

## State model

What state each family's MCU holds and what changes it: the mode, each mode's
parameters, brightness, the power flag, what is saved to non-volatile memory
and when, what the light boots into, what the light's own panel changes, which
records the MCU writes to the Bluetooth chip, and any timers or implicit
transitions. Timings are INFERRED from the SysTick configuration and main-loop periods;
INFERRED and UNKNOWN mark the rest. RAM addresses do not depend on the load
base; flash addresses are at each image's base.

### Common to every family

| Fact | By family |
|---|---|
| Brightness | **one variable shared by every mode**: C1 (all 46; the selfie register on ML40Bi, ML40R, MA5R, MA5R Plus and ML100Bi keeps its own, `STATE+2`, [c1.md](c1.md#brightness-0-and-the-selfie-register)), C2, C8 (`0x20000007`), C4, C5. **C3 keeps two**: colour temperature `0x20000064`, all effects `0x20000068`. C6 has one level (P0) and no modes; C7 has no brightness variable |
| Per-mode parameters on a mode change | **kept**: each mode's parameters live in their own fields and a mode command writes only its own mode's parameters and the brightness (C1, C2, C3, C4, C5, C8). C4 exceptions: the dimming curve is written by `F0`, `F5` and `FC`; an `F7` with an unknown selector overwrites the running effect's parameter slot. C6/C7: no modes |
| Commands that turn the light on | C1: every mode command (`F0 F1 F2 F7 F8 F9 FA`, as dispatched); not the selfie register write, which never sets the power flag. C8: `F0`, `F7`. C4: `F0 F1 F2 F7 F8 F9 FA` and any `FC` write. C2, C5: none (stored, stays off). C3: `F0`/`F3` light it but the internal off state stays. C6: nothing reads the `FE` flag. C7: no `FE`; UART input discarded while off |
| Local controls and power | C1 TP: power button toggles, knob-up from off turns on. C4: a press of any of the four debounced panel key objects turns it on (`0x0801ac7c`, 115 call sites; which physical key each is UNKNOWN: the pins sit behind GPIO callbacks), and so does a valid DMX frame. C5: any key or knob turns it on. C8: any panel event or brightness change turns it on; an IR remote code toggles off. C3: a panel key toggles brightness to 0 and back. C7: long press of key 0 |
| Power flag persisted | **never**, in any family. (C2 and C8 save their effect-run bit; C3 saves the brightness `FE 01` zeroed) |
| Power at boot | **on**: C1 (42 of 46, see below), C2, C4, C5, C8. C1 exceptions, all gated on a power key or saved option rather than on the power flag: **RS100BI and RS100R boot off** unless PA6 (INFERRED power key) is held low for 700 ms at power-up; ML40Bi lights only if PA4 (INFERRED power key) reads low twice 400 ms apart at power-up, else waits for the key; ML100Bi lights only if its saved "Quick Boot" byte (`STATE+0x7b`) is 1 or after an MCU OTA, else waits for the key. C3: on only when PB12, the `0x0807fc00` marker or `G.bit15`/PE3 says so, else standby (possibly at brightness 0). C6: flag starts 0 and has no effect. **C7: off** until the power key |
| Persistence | C1 TP/TPC: internal flash, 16 wear-levelled slots, ≈ 6 min after the last change. C1, 29 others: I²C EEPROM, diff + 80-count debounce, ≈ 2 s; RS100BI/R: I²C EEPROM, diff + 60-count debounce, ≈ 1.5 s; ML80Bi, ML100R, ML150_RF, ML150Bi: internal flash, 8 slots, 80-count debounce, ≈ 2 s; ML40Bi, ML40R, MA5R: one flash record, CRC checked every 2 s, written when it changed (≤ 2 s, not deferred by further changes); MA5R Plus: flash, ≈ 2 s after the last frame; C30R: flash, ≈ 1 s after the last frame; ML100Bi: flash, 1–2 s after the last change. C2 and C8: internal flash, 25 × 80-byte slots, ≈ 0.75 s after the last frame, ≈ 1.25 s after a panel event. C3: internal flash, 64 × 24-byte slots, ≈ 2.4 s after any frame, and at once before the standby reset. C4: I²C EEPROM, four savers, ≈ 0.5 s after the last change. C5: I²C EEPROM, byte diff every ≈ 0.55 s. C6: internal flash, checksum-gated every ≈ 2 s. C7: flash, on explicit commits only. No family saves on power loss (some C1 images save at once on a key power-off) |
| Boot state | the saved mode and parameters (C1, C2, C3, C4, C5, C8); except the gel number on C1 TP/TPC and on C4 (not saved; boots at number 0). C6: last P0–P3. C7: slot 0 |
| Panel changes reported | C1 TP/TPC: yes, a report ≈ 2 s after. Other 40 C1: no. C2, C8: yes, the debounced report. C3, C4, C5: no. C4 and C6 answer `FC` reads from live values. C7: `DF` on a slot change |
| Records written | C1: `A0` CCT, `A1` HSI, `A2` RGBW (TP), `A9` RGB (MG), `A8` gel, `AA` xy (MG), `A7` effect, `A6` battery (15 images, [below](#what-the-lights-do-with-app-fields)); TP in xy writes nothing. C2: `A0`, `A1`, `A2`, `A7`; LP400R gel only as the `F8` echo in `A8`. C8: `A0`, `A7` (echoes and reports). C3: `A0`, `A3` (echoes, and the `FD 01` reply). C4: `A7` only. C5, C6, C7: none. **No image with `F7` effects writes `A3`**: effects go to `A7` |
| After a command | C1: report of the current mode, twice, no echo. C2, C8: echo, then a report after the save debounce. C3: echo. C4: `F7` echo only. C5, C6, C7: nothing. `FE`, where echoed, is echoed as `AE`, which the Bluetooth chip drops |
| Unknown effect selector | C1 TP (≥ 17), C1 LE300Bi/MG1200R (≥ 14), C2 (≥ 12; LP400R ≥ 14), C8 (≥ 12; 10 is a no-op, 11 is stored as 10), C4 (≥ 14, and any negative but −1): mode and brightness already written, so the stored effect starts (C4 negative: no frame is queued). C5 OP100BI: brightness written, symbol ignored. C3: unknown `F3` symbol leaves the mode unchanged but writes effect brightness and a speed slot |
| Effects ending by themselves | **none**, in any family traced (C1 TP2R, LE300Bi, MG1200R; C2; C4; C5; C8): no effect code writes the mode, the power flag or the brightness. One-shot *trigger* effects exist (C1 TP2R selectors 0, 1, 8; C4 `E+1` = 1 or 2; INFERRED the same for the trigger flags C5 and C8 set on parameter value 2): they play once per trigger, then stay dark, still in effect mode, until the next trigger |
| Mode numbering | C1 TP/TPC 0 CCT, 1 HSI, 2 RGBW, 3 gel, 4 effect, 5 xy; C1 MG, M300R, LA, LE R, MS, RS, ParTrix, MA5R, C30R, ML40 0 CCT, 1 HSI, 2 RGB, 3 gel, 4 xy, 5 effect; ML100R, ML80Bi effect 3; ML150_RF, ML150Bi effect 4 (ML150_RF xy 5); C1 bi-colour 0 CCT, 5 effect. C2 LP Bi and C8 0 CCT, 1 effect; LP R 0 CCT, 1 HSI, 2 RGBW, 3 gel, 4 effect. C3 0 CCT, 1–7 effects. C4 0 none, 1 CCT, 2 HSI, 3 xy, 4 RGBW, 5 multi-channel, 6 gel, 7 effect. C5 OP Bi 0 CCT, 5 effect; OP200R as C1 MG; **C5's mode follows the displayed page**. C6: none. C7: pixel slot 0–9 and modes 10, 11, 13 |

### What the lights do with app fields

Frame fields and values whose meaning only the firmware settles.

#### Dimming curve, `F0` byte 4

**One algorithm and one table set serve almost every image that applies a
curve.** TP2R `0x0802d040` (called through `0x08012cb4` from 35 output sites,
brightness as per mille): the input is clamped to ≤ 1000; 0 and 1000 are
returned as they are; a curve value > 3 is treated as 0, and **curve 0 returns
the input unchanged (linear)**. Otherwise it picks three neighbouring points of
an 11-point u16 table at x = 0, 100, …, 1000 ‰ and evaluates the quadratic
through them in float (`0x0802fcd0`); the result is truncated and clamped to
1..1000 (`0x0802d1ea`–`0x0802d1f6`). TP2R tables:

| Value | Table | Points at 0, 100, …, 1000 ‰ | Shape |
|---|---|---|---|
| 0 | — | identity | linear |
| 1 | `0x08039a5e` | 0, 12, 41, 113, 263, 495, 728, 883, 956, 990, 1000 | S-curve |
| 2 | `0x08039a32` | 0, 10, 30, 60, 120, 180, 280, 400, 560, 760, 1000 | exponential (convex) |
| 3 | `0x08039a48` | 0, 230, 430, 580, 710, 800, 880, 930, 970, 990, 1000 | logarithmic (concave) |

Output in ‰ for an input of 1, 10, 50, 100, 250, **500**, 750, 900 ‰
(computed from the algorithm and tables; 1000 → 1000 for every curve):

| Curve | 1 | 10 | 50 | 100 | 250 | 500 | 750 | 900 |
|---|---|---|---|---|---|---|---|---|
| 1 S | 1 | 1 | 3 | 12 | 71 | 495 | 929 | 990 |
| 2 exp | 1 | 1 | 3 | 10 | 43 | 180 | 475 | 760 |
| 3 log | 2 | 24 | 118 | 230 | 511 | 800 | 951 | 990 |

All three are monotonic. The same three tables, byte for byte, and the same
mapping (an FPU copy of the function in most images: LE300Bi `0x08017c5c`,
MG1200R `0x08027c78`, OP100BI `0x080234c4`) are in TP ×3, TPC ×3, MG1200R,
MG2400R, MG4K, MG4KR, MG6K, M300R, ML80Bi, ML100R, ML150_RF, ML150Bi, the six
LA images, MS60R/Bi, MS15R, RS60R/Bi, RS100BI/R, the four LE Bi images,
LE300R/200R, LE200D, DL625Bi/330Bi, ParTrix_S and OP100BI/OP200BI. MA5R, MA5R
Plus, C30R and ML100Bi use the same code (MA5R `0x08014800`) with raised low
ends (exp 0, 60, 80, 100, 130, 180, …; log 0, 150, 400, 580, …; S 0, 60, 80,
180, 263, …; MA5R tables `0x0802dede`, `0x0802def4`, `0x0802df0a`), so at
1/10/50/100/250/500/750/900 ‰: S 1/7/35/60/120/495/929/990, exp
1/7/35/60/90/180/475/760, log 1/10/62/150/498/800/951/990.

Where each image keeps the curve, and who writes it (every write checks < 4):

| Images | Curve variable | `F0` byte 4 | Other writers | Default |
|---|---|---|---|---|
| TP, TPC | settings `+0x0b` | stored (`0x0801233e`–`0x08012346`) | panel | **2** (exponential) |
| MG1200R and MG2400R, MG4K, MG4KR, MG6K, M300R, MS60R/Bi, MS15R, RS60R/Bi, ML80Bi, ML100R, ML150_RF, ML150Bi, LE300R/200R | `STATE+0x15f` | stored (MG1200R `0x0800d622`; ML100R `0x08005cfc`; ML80Bi `0x08004dea`; LE300R `0x080097d8`) | MG1200R: `F5` byte 2 (`0x0800d826`), an `FC` write (`0x0800d96e`), panel (`0x0803c83e`), EEPROM restore | 0 (MG1200R `0x08042810`) |
| RS100BI, RS100R | `STATE+0x161` | stored (`0x080050c8`, `0x08005a40`) | | |
| ParTrix_S | `STATE+0x162` | stored (`0x0800d5f2`) | | not read |
| MA5R, MA5R Plus, ML100Bi; C30R | `STATE+0x75`; `+0x73` | stored | | |
| **LE300Bi/200Bi/150Bi/600Bi, DL625Bi/330Bi, LE200D, the six LA images** | `STATE+0x15f` | **ignored**: the `F0` handler never reads byte 4 | only the defaults (LE300Bi `0x0802f0c0`, 0 = linear) and an NDEF-record parser (LE300Bi `0x0802ab18`: a `B2` record sets curve and fan, an `F0` record curve, brightness and power; INFERRED an NFC tag, as on SL RF) | 0 |
| **ML40Bi, ML40R** | `STATE+0x75` | stored, but **no curve is applied**: no curve table or function exists; the value only indexes brightness-cap tables (ML40Bi `0x0801794e`, e.g. 20/36/52/9 at `0x0802bcda`) | | |
| SL200/SL300 RF | `C+0x11` | stored; > 3 → 0, so `FF` resets to linear | `F5` byte 2, `FC` register 5, NFC, panel | 0 |
| OP100BI/OP200BI | `+0x31` | stored (`0x080195a0`) | panel | 0 |
| OP200R | `+0x36` | stored | | 0 |
| UL150Bi II | `0x200000a7` | stored; > 3 → 0 | panel (steps 0..3), restore | 0 |
| C2 (six LP), C8 | — | **ignored**; no curve variable or table exists | | |

Family differences in what the curve does:

- **SL RF** (`0x08026de8`, tables `0x080507ce` S, `0x080507a2` exp,
  `0x080507b8` log, first entry 1 instead of 0): same algorithm and mapping,
  then **every curve, linear included, is remapped to a floor**
  (`0x08026da4`): 1..1000 → 15..1000, or 7..1000 when control mode `C+0x0e`
  is 1; 0 stays 0.
- **OP200R** has no tables; `0x0801a16c` works on a 0..65535 value (INFERRED
  brightness, `0x20000e24`): 1 is a logistic S,
  65535·(1/(1+e^(6−12t)) − 0.0024726)·1.00497 (`0x0801a192`–`0x0801a1ca`);
  2 is 65535·t^1.618 (`0x0802286c`); 3 is 65535·t^0.618 (`0x080228ac`); 0
  unchanged. At 1/10/100/250/500/750/900 ‰: S 0/0.3/5.7/45/500/955/994, exp
  0/0.6/24/106/326/628/843, log 14/58/241/425/652/837/937.
- **UL150Bi II** applies a real curve as well as its cap
  ([C3](c3.md)): the CCT output (`0x0800d748`–`0x0800d77a`) scales by
  row[curve][%] / row[0][%] of a 4 × 102 u16 table at `0x08073f6c`. Row 0 is
  the calibration (72, then 300 at 10 %, 1520 at 50 %, 3600 at 100 %); row 1 an
  S (81, 150, 1552, 3451 at 10/25/50/75 %); row 2 exponential (79, 124, 305,
  860); row 3 logarithmic (1671, 2773, 3354, 3541). **Effects do not get the
  curve**: the only output-side readers of `0x200000a7` are this CCT routine
  (`0x0800d74a`, `0x0800d750`) and the limiter (`0x08010888`–`0x080108b8`);
  the rest are menu display (`0x08008f92`–`0x0800916c`, `0x08011da8`), the
  panel, which steps it 0..3 (`0x0800fb12`–`0x0800fb24`,
  `0x0800feb6`–`0x0800fecc`), `F0`, boot and defaults.
- **LE Bi and SL RF fan caps** are indexed by the curve too (LE300Bi
  `0x0801b874`, fan-2 table `0x0802f240` 700/590/870/390 ‰; SL RF
  [C4](c4.md)); OP100BI's cap selector 1 caps at 100/286/373/42 ‰ for curve 0–3
  (table `0x08044f0e`, [C5](c5.md)).
- **C2 and C8 are linear with a floor**: LP400Bi's CCT output
  (`0x080199e0`) uses `0.85·b + 5` %, LP800Bi (`0x080105c4`) `0.97·b + 3` %,
  then a per-100 K channel-weight table.

So every value's shape matches the order 0 linear, 1 S, 2 exponential, 3
logarithmic wherever a curve exists; the byte does nothing on LE Bi, DL, LA,
LE200D, LP and LP800Bi, and only caps brightness on ML40.

#### Battery record `A6`

Fifteen images dispatch `F6` and build `A6`, and they are the images with a
battery: TP ×3, TPC ×3, MS60R, MS60Bi, RS60R, RS60Bi, ML100Bi, RS100BI,
RS100R, MA5R, MA5R Plus, C30R, MS15R. No other image builds one (the `#0xA6`
hits in MG1200R `0x08019526` and ML40Bi `0x0800aee8`, `0x08004d26` fill other
buffers, and neither dispatches `F6`). The frame is
`A6 <state> <h> <m> <pct> FF FF`:

| Images | `state` | `h m` | `pct` (bit 7 clear) |
|---|---|---|---|
| TP, TPC (builder `0x080126a6`) | **2 charging, else 1** — never 0 or 3. Charging (`0x200003c3`) = Smart-Battery BatteryStatus (reg `0x16`) INITIALIZED set, DISCHARGING clear, and charge < 100 % (`0x08011d06`–`0x08011d22`, `0x08011dd4`–`0x08011df8`) | time to full (reg `0x13`) while charging, else time to empty (regs `0x11`/`0x12`), split /60 %60, capped 99:59; `FF FF` at ≥ 99 h (`0x08011e4e`–`0x08011f9c`) | RelativeStateOfCharge (reg `0x0D`), ≤ 100 |
| MS60R (`0x08005cea`), MS60Bi (`0x0800501e`), RS60R (`0x08005afa`), RS60Bi (`0x08004f0e`) | **3 when the battery never answered** (MS60R `0x200002af` == 0; byte 4 is then left unwritten, INFERRED stale), **2 charging** (DISCHARGING clear and < 100 %, `0x08005614`–`0x0800562a`), **else 1** | minutes `0x200002b8` when ≤ 5999 | reg `0x0D` |
| ML100Bi (`0x08004d2a`), RS100BI (`0x08005242`), RS100R (`0x08005d34`), MA5R (`0x08004eb2`), MA5R Plus (`0x08004ebc`), C30R (`0x08004ea2`) | 2 if a charge flag is set, else 1 (C30R: `0x20000148` = bits 6..8 of register `0x16` of an I²C charger IC, `0x0800b044`, `0x0800b228`; the flag's writer on the others not followed, same builder shape) | always `FF FF` | `STATE+0x78` (MA5R, MA5R Plus, ML100Bi), `+0x16b` (RS100), `0x2000000c` (C30R) |
| MS15R (`0x08005d3a`) | 2 if bit 1 of its battery byte, else 1 | minutes, only when not charging | `+1` |

TP/TPC read a Smart Battery on SMBus address `0x0B` (`0x08011aae`, poll state
machine `0x08011d30`); after 9 failed status reads they set bit 2 of
`0x200003bc` and zero `pct` and the charging flag (`0x08011dbc`–`0x08011dd0`),
so a missing battery reports state 1 at 0 %. `A6` goes out in reply to `F6`
(`0x0801253e`), at once when the charging flag changes, and otherwise every
500 idle scheduler calls (`0x080120e8`, from `0x08012928`; ≈ 10 s, INFERRED).
**So state 1 means not charging** (discharging, full, or no battery answering),
**2 charging**, **3** (MS/RS60 only) no battery answering (INFERRED: running
on external power). **No published image sends state 0.** Which chip is the
C30R's charger IC is UNKNOWN: the image names only register numbers.

#### `F1` byte 5 (the mode byte)

**No published image reads it.** Every `F1` handler reads brightness `[1]`,
hue `[2..3]` little-endian, saturation `[4]`, and on some `[6]` as tenths, and
nothing else: TP/TPC (`0x08012374`–`0x080123b6`); MG1200R (`0x0800d644`,
tenths) and likewise MG2400R, MG4KR, ML100R, MS60R, RS60R, M300R, ML150_RF,
RS100R, ParTrix_S, MS15R; the LA images (LA300Bi included, `0x08008de6`), LE300R/200R
(`0x080097f2`), MA5R, MA5R Plus, C30R, ML40R (`0x08004cc2`) and LP400R/600R/1200R
without tenths; SL200/SL300 RF (`0x080251b4`, frame at `sp+4`: `sp+9` is
never loaded) and OP200R (`0x080188a8`) with tenths. The other images have no
`F1` handler at all.

#### Brightness 0 in each mode

What a mode command sent at 0 % does, for each mode command a family handles:
whether the handler takes 0, whether the output goes dark, whether the light
stays on internally, and what the next non-zero command brings back. Read from
the handlers and the output path of each representative.

**In every family, a mode command at 0 % stores 0, drives the output to 0,
changes no power state beyond what the same command does at any brightness,
and the next non-zero command lights the light again with nothing else lost.**
No handler has a lower bound: each clamps only from above (≤ 100 %, or
≤ 1000 ‰). Every output path either tests the level for 0 or multiplies by it.
Every floor that lifts low levels applies only to a non-zero level: TP2R
15 ‰, MG1200R +9 or +5 ‰, LP 5 % (CCT) and 30 % (colour, gel), LP800Bi 3 %,
SL RF 15 or 7 ‰ and 100 ‰ in effects, and OP's gamma table.

| Family, image | Commands at 0 % | Taken as 0 | Output | Power state | Written up |
|---|---|---|---|---|---|
| C1 TP2R (= TP4R, TP8R; TPC the same code) | `F0 F1 F2 F7 F8 FA` | yes; each clamps only ≤ 100 (`0x080122e4`, `0x08012362`, `0x080123e6`, `0x08012440`, `0x08012474`, `0x08012504`) | **dark**. The output routine (`0x0802245a`–`0x0802249a`) takes brightness ×10 through a 10-pass ramp (`0x08024ce4`), the curve (`0x08012cb4` → `0x0802d040`, 0 → 0 at `0x0802d056`) and `0x08025834` (0 → 0 at `0x08025838`), and every mode's renderer takes the result as its level: CCT channel duties are weight × level (`0x08025a44`), and the effect level is `0x2000035c` (`0x080225b6`) | on: every handler writes power 1 | the report of that mode at 0 (`A0 A1 A2 A7 A8`); `FA`: none |
| C1 LE300Bi (LE Bi, DL, LE200D) | `F0 F7` | yes; ×10 when < 100 (`0x08008ce4`, `0x08008d2a`) | **dark**. `0x0800f510`: fan cap `0x0801b874` (a minimum, so 0 stays 0), curve `0x08017c5c` (0 → 0 at `0x08017c6a`), `0x08008fc4` (0 → 0 at `0x08008fcc`); CCT `0x0800f5fc`; effect level `0x20000224` (`0x0800f566`) | on (`0x08008ce0`, `0x08008d26`) | `A0`/`A7` at 0 |
| C1 MG1200R (MG2400R, MG4KR the same `F0`) | `F0 F1 F7 F8 F9 FA` | yes; ×10 + tenths (`0x0800d5e8`, `0x0800d64c`, `0x0800d698`, `0x0800d6d0`, `0x0800d75e`, `0x0800d7ae`) | **dark**. `0x08018b3e`: fan cap `0x080182c8` (a minimum), curve `0x08027c78` (0 → 0 at `0x08027c86`), `0x0800e0a4` (0 → 0 at `0x0800e0a8`), then the mode's renderer (`tbb` `0x08018b68`) with that level; effect level `0x20000d4c` (`0x08018bfa`) | on | report at 0; `FA`: none |
| C1, the other images | `F0` read in all 46; other handlers only in the three above | yes in all 46: ×10 when < 100, or the raw byte (ML40Bi, ML40R, MA5R, MA5R Plus, C30R, ML100Bi) | INFERRED dark: the same curve code returns 0 for 0 wherever a curve exists (MA5R `0x08014810`), and MA5R's CCT renderer outputs nothing at level 0 (`0x0802bd4a`–`0x0802bd54`). ML40Bi and ML40R apply no curve; their output was not traced | on | as the traced images |
| C1 selfie register (ML40Bi, ML40R, MA5R, MA5R Plus, ML100Bi) | `FC 05 00 01 02 bb tt` | yes; raw byte, no clamp, into **its own brightness** `STATE+2` ([C1](c1.md#brightness-0-and-the-selfie-register)) | **dark** (MA5R): the selfie brightness goes ×10 through the curve (`0x0800bc70`–`0x0800bc8e`) to the mode-6 case (`0x0800bcbc`) → `0x0800f2b8`, which leaves both channel duties 0 when the level is 0 (`0x0800f2ca`–`0x0800f2d2`) | **unchanged**: the register write never writes the power flag | not read |
| C2 LP400Bi (LP600Bi, LP1200Bi) | `F0 F7` | yes (`0x08012512`; `F7` `0x080127e6`) | **dark**: the CCT output (`0x080199e0`) writes zero duties when the brightness is 0 (`0x080199fe`–`0x08019a06`); the effect render blanks at 0 (`0x08019250`–`0x08019254`) | unchanged: neither touches `F.bit21`, so an on light stays on and an off light stays off | echo, then report at 0 |
| C2 LP400R (LP600R, LP1200R) | `F0 F1 F2 F7 F8 F9` | yes; each stores the raw byte (`0x0801350a`, `0x080135ce`, `0x08013604`, `0x080138fe`, `0x08013d1e`, `0x08013de2`) | **dark** in every mode: CCT `0x0801ef60` (zero test `0x0801ef8a` → `0x0801f130`), HSI `0x0801a27c` (`0x0801a2d2` → `0x0801a552`), RGBW `0x0801dd28` (`0x0801dd60`–`0x0801dd7c` → `0x0801de12`), gel `0x08018c04` (`0x08018c22` → `0x08019eb2`), effect `0x0801e78c` (`0x0801e7b4`) ([C2](c2.md#brightness-0)) | unchanged, as LP400Bi | echo; report except in gel |
| C3 UL150Bi II | `F0 F3` | yes; ≤ 100 only (`0x0800acb8`, `0x0800ad66`) | **dark**: `0x0800d678` sets both channels to 0.0 at level 0 (`0x0800d69a`–`0x0800d6b0`), for CCT (`0x0800d9ae`) and for an effect at effect brightness 0 (`0x0800d9dc`–`0x0800d9e6`, the effect engine skipped) ([C3](c3.md#brightness-0)) | unchanged; `F.bit14`/`bit6` untouched | echo `A0`/`A3` at 0 |
| C4 SL RF | `F0 F1 F2 F7 F8 F9 FA`; also `FC` register 6 with v < 100 | yes; `[pct]*10+[tenths]`, ≤ 1000 only | **dark** at the MCU: the curve returns 0 before its floor (`0x08026dfc`), every renderer gets level 0 (`0x20000112`, `0x08047dc6`); control mode 2 sends 0 for 0 (`0x08047e34`); effect level `0x2000002c` = 0 (`0x0804b7aa`). What the driver board shows for a zero frame is not in the corpus ([C4](c4.md#brightness-0)) | **on**: each clears the off byte | only the `F7` echo |
| C5 OP100BI/OP200BI | `F0 F7` | yes; no clamp | **dark**: `0x08011d0a`: cap (a minimum), curve `0x080234c4` (0 → 0 at `0x080234d8`), `0x080233c0` (0 → 0 at `0x080233f4`–`0x080233fe`), CCT output `0x0800a970`; the effect path gets the same level (INFERRED) | unchanged (`0x200000c0` untouched) | none |
| C5 OP200R | `F0 F1 F7 F8 F9 FA` | yes (`F8` clamps only ≥ 100) | INFERRED dark: the renderers were not traced; each of the four curve shapes of `0x0801a16c` is 0 at 0 | unchanged | none |
| C8 LP800Bi | `F0 F7` | yes (`0x080057ec`–`0x08005822`, `0x080059c6`) | **dark**: the CCT output (`0x080105c4`) writes zero on 0 (`0x080105d2`–`0x080105de`); the effect engine blanks at 0 (`0x0801045c`–`0x08010462`) | **on**: both clear `F.bit21` | echo, then report at 0 |

What comes back, and what else changes:

- **The next non-zero command restores the output.** A 0 % command writes the
  same fields as the same command at any other brightness, and every mode
  frame carries its mode's full parameter set, so nothing is lost that the
  restoring frame does not itself set. Brightness 0 is an ordinary value: no
  family keeps the previous brightness behind it (unlike C3's `FE 01`).
- **Tenths count.** Where the handler adds a tenths byte (MG1200R-style images,
  SL RF, OP), 0 % with tenths 1–9 is 1–9 ‰ and lit (MG1200R `0x0800d5f8`);
  off needs both bytes 0.
- **0 % is saved and survives a power cut.** It is saved like any brightness
  ([Persistence](#common-to-every-family)), and no boot restore refuses 0 (C2
  and C8 clamp only > 100, C3 loads it raw, C4 only > 1000), so a light off at
  0 % boots on and dark; a light off by `FE` boots lit. TP and TPC save only
  ≈ 6 min after the last change, so a power cut sooner boots at the previous
  brightness.
- **C3**: the panel on/off key treats brightness 0 as its own off and restores
  the backup `0x20000066` on the next press (`0x0800f4b2`–`0x0800f50e`), so
  after a 0 % command the key lights the light at whatever that backup last
  held (INFERRED from the toggle logic).
- **C1 LE300Bi and MG1200R write the fan cap back into the stored brightness**
  (`0x0800f51e`, `0x08018b4e`), as SL RF does: a non-zero brightness above the
  current cap is lowered for good. It does not touch 0.
- **Readback.** The 0 is visible to a status poll only where the family writes
  a record after the command (column "Written up").

Limits: the output path was traced in TP2R, LE300Bi, MG1200R, MA5R (CCT and
selfie), LP400Bi, LP400R, UL150Bi II, SL200 RF, OP100BI and LP800Bi; per-effect
renderers were not walked (each receives level 0 and none of them was read at
it); SL RF's driver board is outside the corpus. The SH79F6442P lights are
not covered: their firmware is unpublished.

## Open

What the published images cannot settle, and why. Everything else once listed
here is answered in the sections above.

- **The SL60II Bi and SL200III Bi.** Their SH79F6442P firmware is not
  published, so nothing about them can be traced to code; whether `F0`/`F3`
  sent while off turn an SL60II Bi on is a live test.
- **Absolute timings.** Every time in this document is a tick count times a
  tick period INFERRED from the SysTick or timer set-up and the main-loop
  structure; the real periods need a live measurement. The LT1 cannot even be
  given an INFERRED period: its SysTick is set by the bootloader, which is
  not in the corpus ([C7](c7.md)).
- **What a light shows when its MCU queues nothing** (SL RF modes 0 and 5 and
  negative effect selectors, and what the SL RF driver board does with each
  12-byte frame): decided by driver-board firmware that is not in the corpus
  ([C4](c4.md)).
- **Physical meaning of pins and supply classes**: which key is PA4
  (ML40Bi), PA6 (RS100BI/R) or each SL RF key object, which way the UL150Bi
  II's power switch pulls PB12, and which supply each UL150Bi II power-source
  class is. The images carry no schematic and no strings for them; the
  readings above are INFERRED from the logic.
- **Names the images do not carry**: the user-facing labels of the SL RF fan
  modes, control mode and "frequency", the OP output-cap selectors, the OP
  and C8 effect symbols, EC7B's GUI-only variables, and the C30R's charger IC.
  Only menu indices or register numbers are in the images.
- **Stores through computed pointers.** Every "nothing writes X" result
  (the C1 power flag and panel counter, C2/C8 bit 2, the SL RF gel number
  `S+0x26`, EC7B's `FE` flag reader) rests on literal-base and escape
  analysis; a pointer built arithmetically at run time, an out-of-bounds
  indexed write or DMA cannot be excluded statically.
- **Per-effect rendering.** At state level no effect ends by itself in any
  traced family; whether a particular pattern pauses inside its renderer is
  invisible to the protocol and would need each renderer emulated.
