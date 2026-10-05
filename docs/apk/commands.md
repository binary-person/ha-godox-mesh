# Frames the app sends and parses

This is part of the APK evidence layer: it records only what the decompiled app does; conclusions combining layers live in [../consolidated/](../consolidated/). Citations and abbreviations are explained in [README.md](README.md#scope-and-evidence-standard).

**Fallback listings.** Where jadx's normal output leaves a method
undecompiled, this file and [state.md](state.md) cite jadx's fallback
listing instead, which gives every instruction of the method. A citation
`FB <Class>:<line>` means the file jadx 1.5.6 writes for

```bash
jadx --decompilation-mode fallback --single-class '<Class>' -d <out> nocommit/apk/Godox+Light_4.1.0_APKPure.apk
```

that is `<out>/sources/<outer class path>.java` (an inner class is written
inside its outer class's file), with line numbers in that file. An anonymous
class that jadx inlines needs `--no-inline-anonymous` as well, and is then
written to a file of its own. The listing is regenerated, not committed.

## Frame builders

All Godox frames share one CRC: `crc = TABLE[crc ^ (b & 0xFF)]` starting from 0
(`com/godox/agm/CRC8Util.java:32-38`), with the 256-entry table at `:17`. The
table begins `0, 94, 188, 226, …` and ends `…, 107, 53`, which is the
Dallas/Maxim CRC-8 (reflected polynomial `0x8C`, init 0, no final XOR). **The
app never checks the CRC of a received frame**: `onGodoxDataResponse` never
reads the last byte (SDC:112-246).

| Name | Builder | Layout | Carrier |
|---|---|---|---|
| V2 | `sendAgreementDataV2(model, end, data, addr, isResponse)` GCA:108-120 | `[model][d0..d4][end][crc]`, 8 bytes; unused data bytes are `FF`; CRC over bytes 0..6 | mesh `0x0211F0` |
| V3 | `sendAgreementDataV3(cmd, data, addr, isResponse)` GCA:122-135 | `[cmd][len][data…][crc]`; `len = data.length + 3`, the whole frame | mesh `0x0211F0` |
| Register | `sendGodoxMeshAgreementData` GCA:137-139 | V3 with `cmd = GodoxOrder.Send` | mesh `0x0211F0` |
| GATT | `sendGodoxGattAgreementData(cmd, data, isResponse)` GCA:829-880 | V3 layout; every caller passes `cmd = GodoxOrder.GATT` | GATT write, service `fff0`, char `fff3` |

- V2 rejects 0 or more than 6 data bytes (GCA:109-111). A 6-byte payload would
  overwrite the end byte; no caller passes more than 5.
- GATT writes are `WRITE_NO_RESPONSE` unless `isResponse`, which no caller sets
  (GCA:846-849). They carry no mesh address: the frame goes to whichever node is
  the current GATT connection, and every GATT sender ignores its `address`
  argument (GCA:566-575, 762-781, 829-880).

`GodoxOrder` values (GO:17-20):

| Constant | Value | Used as |
|---|---|---|
| `Send` | `0xFC` (252) | first byte of every register request |
| `Response` | `0xAC` (172) | first byte of a register reply |
| `Report` | `0xDF` (223) | first byte of an unsolicited report |
| `GATT` | `0xBB` (187) | first byte of a GATT-channel frame, and accepted as a reply |

**The default-argument trap.** `sendGodoxMeshAgreementData$default` sets
`isResponse = true` whenever `(mask & 4) != 0` (GCA:141-146). The five
calls written `sendGodoxMeshAgreementData$default(this, addr, bytes, false, 4,
null)` therefore send **reliable** requests despite the literal `false`
(GCA:508, 512, 516, 525, 734).

## Every command the app sends

"Reply?" is the reliable flag (yes = `isResponse` true). Frames are shown with
the CRC as `cc`. Callers are one representative site each.

### V2 frames (8 bytes)

| First byte | Frame | Fields | Reply? | Builder | Caller |
|---|---|---|---|---|---|
| `F0` | `F0 bb tt gm cv g2 pt cc` | brightness %, Kelvin ÷ 100, `gm + 50`, dimming curve (`0..3`, else `FF`), raw signed gm (or 0), brightness tenths | no | GCA:186-188 | CEA:122-131 |
| `F1` | `F1 bb hL hH ss mm pt cc` | brightness, hue **little-endian**, saturation, mode | no | GCA:465-467 | CEA:312-316 |
| `F2` | `F2 bb rr gg bb ww pt cc` | brightness, R G B W | no | GCA:469-471 | CEA:430 |
| `F3` | `F3 bb sy sp FF FF pt cc` | brightness, effect symbol, speed (old effects) | no | GCA:202-204 | CEA:352 (`getSymbol() - 1`) |
| `F4` | `F4 bb br nn sa hu pt cc` | brightness, brand, number, **sat before hue** (gel card V1) | no | GCA:190-192 | CEA:194 |
| `F5` | `F5 cd FF FF FF FF FF cc` | fan code, from the model's `fanSpeedModes` ([per-model option lists](#per-model-option-lists)) | no | GCA:182-184 | FNMF:973 |
| `F5` | same | deprecated legacy mapping of mode/speed | no | GCA:162-180 | legacy fan presenter |
| `FC` | `FC 00 bb pt FF FF FF cc` | deprecated "brightness offset"; no caller | no | GCA:148-151 | none |
| `FD 01` | `FD 01 FF FF FF FF A6 cc` | read cache record; end byte `A6` (battery) | **yes** | GCA:548-552 | `com/godox/ble/mesh/meshnetwork/MeshBatteryPowerHelperKt$onMeshBatterPowerObserver$1.java:145` |
| `FD 02` | `FD 02 FF FF FF FF FF cc` | BT firmware version | **yes** | GCA:554-558 | `…/firmware/vm/UpdateFirmwareViewModel$getFirmwareVersion$2.java:75` |
| `FD 03` | `FD 03 FF FF FF FF FF cc` | MCU version | **yes** | GCA:560-564 | `…$getMcuVersion$2.java:80` |
| `FD 04` | `FD 04 FF FF FF FF FF cc` | "open PA" before BT OTA | **yes** | GCA:806-810 | `…$openPaUpgrade$2.java:58` |
| `FE` | `FE 00/01 FF FF FF FF FF cc` | power; **`00` = on**, `01` = off (`!isSwitch ? 1 : 0`); sent twice | no | GCA:481-485 | FCVM-on:76, FCVM-out:72 (see [The app's model of a light's state](state.md#the-apps-model-of-a-lights-state)) |

Notes:

- `F0`: the app always sends `gm + 50` in byte 3, and byte 5 is the raw gm
  only when the model supports green/magenta (CEA:126-130).
- `F0` byte 4, the dimming curve, is `CctModel.circleMode` (default 0,
  `com/godox/ble/mesh/modelfixture/CctModel.java:8`), sent with every `F0`
  (CEA:126-130); anything outside 0–3 goes out as `FF` (GCA:187). Two screens
  offer it, each as the same list in the same order: 0 `light_word95`
  "Linear", 1 `light_word96` "S-Curve", 2 `light_word97` "Exponential", 3
  `light_word98` "Logarithmic" (English strings from `resources.arsc`).
  - The **CCT screen**, when the model's `dimmingCurveMode` is **1**
    (`MODE/CctModeFragment.java:451-457`, `:595-605`; list at `:239-269`).
    A pick stores the position with `changeCctJson(circleMode = i)`
    (`:474-477` → FCVM:336-360) and queues a CCT frame
    (`sendQueueAddData(1, true)`, `MODE/CctModeFragment.java:508-511`), which
    goes out only while the app believes the light is on
    ([state.md](state.md#how-stored-state-becomes-a-frame)).
  - The **More-settings screen**, when `dimmingCurveMode` is **2**
    (FNMF:778-780). A pick is stored with `setCircleMode(i)` (FNMF:441) and
    sent at once (FNMF:465).
  - The value comes from the product catalogue (see
    [Per-model option lists](#per-model-option-lists)). In the catalogue
    bundled with the app, `dimmingCurveMode` is 0 for 127 products and 1 for
    85, and never 2, so with that data only the CCT screen offers a curve. A
    group takes the lowest `dimmingCurveMode` of its members
    (`ui/home/helper/ContentCoverUtil.java:121-122`).
  - Which curve a light applies for each value is not in the app; see
    [../firmware/mcu/README.md](../firmware/mcu/README.md).
- `F1` byte 5, the mode byte, is not named or interpreted anywhere in the app.
  The values each sender passes:
  - **0**: the current HSI screen, from `startOrderEvent` (FCVM:1563, via
    CEA:312-316). Also the older `ui/light_old` code:
    `viewmodel/SceneLightControlVM.java:396` (through
    `BaseLightOrderViewModel.sendHsiOrder$default`,
    `base/BaseLightOrderViewModel.java:86-93`) and
    `fragment/presenter/DimmingModePresenter.java:173`.
  - **1**: `ui/light_old/fragment/presenter/AudioEffectPresenter.java:66, 68`.
  - **2**: `ui/light_old/fragment/presenter/ContinuousColorPickerPresenter.java:94, 96`,
    and `BaseLightOrderViewModel.onContinuousColorPicker`
    (`base/BaseLightOrderViewModel.java:251-261`), which is `@Deprecated` and has
    no caller.

  No fragment under `ui/light_old/fragment/` (among them `AudioEffectFragment`,
  `ContinuousColorPickerFragment`, `DimmingModeFragment`) is referenced by any
  other class, and none is named in the unpacked resources (the manifest names
  only `ui/light_old`'s `NfcDMXConfigActivity`). The three presenters are
  constructed only by their fragments. So the current UI sends mode 0
  only; 1 and 2 are sent only from code that nothing reaches. What a light does
  with the mode byte is not in the app; see [../firmware/mcu/README.md](../firmware/mcu/README.md).
- `F0`, `F1` and the other mode frames can carry brightness 0: the slider's
  minimum is 0 (see [state.md](state.md#what-the-app-stores)).
- `FD 01`: the end byte is written `CipherSuite.TLS_DH_anon_WITH_AES_128_GCM_SHA256`
  (GCA:551), which is 166 = `0xA6` (`CipherSuite.java:114`). This is the
  **only** `FD 01` the app builds; no other record selector appears.
- `FD 01/02/03/04` worked bytes, computed with the table above:
  `FD 01 FF FF FF FF A6 48`, `FD 02 FF FF FF FF FF 56`,
  `FD 03 FF FF FF FF FF 61`, `FD 04 FF FF FF FF FF E4`. Power:
  `FE 00 FF FF FF FF FF 7F` (on), `FE 01 FF FF FF FF FF 48` (off).

### V3 frames (variable length)

| First byte | Data after `[cmd][len]` | Reply? | Builder |
|---|---|---|---|
| `F7` | `bb pt st …` new effects; `st` = effect sub-type | no | GCA:206-463 |
| `F8` | `bb pt br tp nH nL sa hu` (gel card V2, 8 B) | no | GCA:194-196 |
| `F8` | `… br tp nH nL sa hu bt cn` (gel card V3+, 10 B); `bt` = `ColorChipJson.getSubBrandCommand()`, `cn` = the gel number again, one byte (CEA:197-198; [sub-brand codes](#catalogue-code-tables)) | no | GCA:198-200 |
| `F9` | `bb pt ty r g b c1 c2 c3` (8-bit channels) | no | GCA:473-475 |
| `F9` | `bb pt ty` + six 16-bit big-endian channels | no | GCA:477-479 |
| `FA` | `bb pt xH xL yH yL` (CIE xy) | no | GCA:487-489 |
| `FA` | same + gamut byte; no caller (definition only) | no | GCA:491-493 |

Gel-card frame choice: colour-chip version V1 → `F4`, V2 → `F8` 8 B,
anything else → `F8` 10 B (CEA:190-200). The versions are numbered from zero:
`ColorChipVersionEnum` gives V1 = 0, V2 = 1, V3 = 2, V4 = 3
(`com/godox/ble/database/table/ColorChipVersionEnum.java:15-18`), so a
catalogue `colorChipVersion` of 0 selects `F4`, 1 the 8-byte `F8`, and 2 or more
the 10-byte `F8`. RGB frame choice: `rgbDisplay` 1 or 2
→ 16-bit `F9` with channels ×1 or ×10; otherwise type 0 → `F2`, other types →
8-bit `F9` (CEA:418-436).

**Gels: what the number is, and what the app shows.** The number a gel frame
carries is the picked gel's `sortNum`
(`ui/fixture_control/mode/ColorChipsModeFragment.java:586`), its index within
brand, sub-brand and version, not its printed number. The gel list is
`assets/colorchips.json` (1,344 entries; each has `colorNum`, `colorName`,
`hexString`, `brandSeries`, `referenceType`, `colorChipVersion`, `sortNum`),
refreshed from the server where that succeeds. `hexString` colours the swatches
and is never sent. The brand byte is 1 for `L-GEL` and 0 otherwise
(`modelfixture/ColorChipJson.java:190-192`). The screen offers a 3200 K / 5600 K
base for versions V2 and up and hue (−10…+10) and saturation (−20…+20) offset
sliders for V3 only (`ColorChipsModeFragment.java:301-332`); V1 sends a fixed
20/20 in the hue and saturation positions, V2 sends 0/0 (CEA:190-199).

`F7` effect sub-types, byte 2 of the data, as written by each builder:

| Sub-type | Builder (GCA line) | Sub-type | Builder (GCA line) |
|---|---|---|---|
| 0 | `changeLightFXFlash` 255 | 10 | `changeLightFXPoliceCar` 279 |
| 1 | `changeLightFXLightning` 263 | 11 | `changeLightFXSOS` 446 |
| 2 | `changeLightFXCloudy` 223 | 12 | `changeLightFXRGBCycle` 320 |
| 3 | `changeLightFXBrokenBulb` 215 | 13 | `changeLightFXLaser` 259 (`Ascii.CR`) |
| 4 | `changeLightFXTV` 450 | 14 | `changeLightFXRGBFadeIn` 355 (`Ascii.SO`) |
| 5 | `changeLightFXCandle` 219 | 15 | `changeLightFXRGBFlow` 393 (`Ascii.SI`) |
| 6 | `changeLightFXFire` 239 | 16 | `changeLightFXRGBChase` 289 |
| 7 | `changeLightFXFirework` 243 | 17 | `changeLightFXMusic` 267 |
| 8 | `changeLightFXExplode` 235 | 18 | `changeLightFXPixelFire` 275 (`Ascii.DC2`) |
| 9 | `changeLightFXWelding` 462 | 19 | `changeLightFXPixelCandle` 271, and `changeLightFXRainbow` 426 |

`changeLightFXRainbow` shares sub-type 19 with Pixel Candle and has no caller;
a search of the sources finds only its definition.

**Colour blocks** (sub-types 14 Fade In, 15 Flow, 16 Chase). These frames are a
fixed header followed by four bytes per block of
`com/godox/agm/bean/ColorBlockBean.java` (`option`, `optionValue`, `sat`):

| Sub-type | Data after `F7 len` | Lines |
|---|---|---|
| 16 Chase | `bb pt 10 speed dir colorLength mode FF FF FF FF FF n` + blocks | GCA:289, 294-311 |
| 15 Flow | `bb pt 0F speed dir colorLength FF FF FF FF FF FF n` + blocks | GCA:393, 401-415 |
| 14 Fade In | `bb pt 0E speed dir colorLength FF FF FF FF FF FF n` + background block + blocks | GCA:336-352, 364-378 |

- A block with `option` 1 is `01 hueH hueL sat`; `option` 2 is `FF FF FF FF`;
  any other option is `opt value FF sat` (GCA:297-311). Fade In's background
  block uses the same rule (GCA:336-350).
- The caller fills the blocks: option 0 carries the colour temperature and
  forces `sat` to 50, option 1 the hue, anything else a value of 0
  (CEA:171-185 Chase, CEA:217-221 Flow, CEA:261-265 Fade In). Fade In's
  background takes the hue if its option is 1, otherwise the temperature with
  `sat` 50, and keeps its own option (CEA:271-279).
- `colorLength` is always the model's `colorLength + 1` (CEA:187, 227, 280), and
  `n` is the number of blocks.
- With no blocks the header is sent alone, at full width (GCA:290, 356, 394).

#### `F7` parameters per sub-type

**Which builder a symbol reaches.** On the newer effect screen each catalogue
effect id becomes `name = getName() - 1` (`MODE/FxModeFragment.java:243`), and
that value is stored as `newEffectSymbol` and compared with the `FxSymbolType`
constants (`com/godox/ble/mesh/ui/fixture_control/helper/FxSymbolType.java:16-35`)
to pick the builder (FCVM:1606-1777; the `effectVersion` 0 branch, FCVM:1606-1613,
goes to `F3` instead). The sub-type the builder writes is not the symbol:

| Symbol (`FxSymbolType`) | Sub-type | Builder (GCA) | Data after `F7 len bb pt st` | Model class initial values (MF/) | Caller (CEA) |
|---|---|---|---|---|---|
| 0 FadeIn | 14 | `changeLightFXRGBFadeIn` 323-384 | colour-block header, background block and blocks ([Colour blocks](#v3-frames-variable-length)) | `FXRgbFadeInJson`: speed 50, direction 0, colorLength 3, no blocks; background `ColorBlock` option 1, hue 0, sat 100 | 252-280 |
| 1 ColorFlow | 15 | `changeLightFXRGBFlow` 386-421 | colour-block header and blocks | `FXRgbFlowJson`: speed 50, direction 0, colorLength 3, no blocks | 208-227 |
| 2 ColorChase | 16 | `changeLightFXRGBChase` 282-317 | colour-block header and blocks | `FXRgbChaseJson`: speed 50, direction 0, mode 0, colorLength 3, no blocks | 169-187 |
| 3 ColorCycle | 12 | `changeLightFXRGBCycle` 319-321 | `speed sat` | `FXRgbCycleJson`: speed 50, sat 50 | 205 |
| 4 LaserLights | 13 | `changeLightFXLaser` 258-260 | `speed sat` | `FXPartyJson`: speed 50, sat 50 | 358 |
| 5 FlashLights | 0 | `changeLightFXFlash` 246-256 | `speed trigger mode option vH vL gm` | `FXFlashJson`: speed 50, trigger 0, mode 0, option 0, optionValue 65 | 309 |
| 6 Lightning | 1 | `changeLightFXLightning` 262-264 | `frequency trigger twinkling temperature` | `FXLightingJson`: frequency 17, trigger 0, twinkling 7, temperature 65 | 340 |
| 7 Cloudy | 2 | `changeLightFXCloudy` 222-224 | `speed lightDark` | `FXCloudyJson`: speed 50, lightDark 30 | 166 |
| 8 BrokenBulb | 3 | `changeLightFXBrokenBulb` 206-216 | `speed option vH vL gm` | `FXBrokenBulbJson`: speed 50, option 0, optionValue 50 | 114 |
| 9 TV | 4 | `changeLightFXTV` 449-451 | `speed option` | `FXTelevisionJson`: speed 50, option 0 | 471 |
| 10 Candle | 5 | `changeLightFXCandle` 218-220 | `speed` | `FXCandleJson`: speed 50 | 120 |
| 11 Fire | 6 | `changeLightFXFire` 238-240 | `speed` | `FXFireJson`: speed 50 | 286 |
| 12 Firework | 7 | `changeLightFXFirework` 242-244 | `speed ember` | `FXFireworksJson`: speed 10, ember 1 | 292 |
| 13 StormLight | 8 | `changeLightFXExplode` 226-236 | `speed ember trigger option vH vL gm` | `FXBombJson`: speed 50, ember 50, trigger 0, option 0, optionValue 65 | 108 |
| 14 Welding | 9 | `changeLightFXWelding` 453-463 | `speed option vH vL gm` | `FXWeldJson`: speed 50, option 0, optionValue 65 | 477 |
| 15 PoliceCar | 10 | `changeLightFXPoliceCar` 278-280 | `mode color` | `FXPatrolWagonJson`: mode 0, color 0 | 364 |
| 16 SOS | 11 | `changeLightFXSOS` 437-447 | `option vH vL gm` | `FXSosJson`: option 0, optionValue 50 | 441 |
| 17 Music | 17 | `changeLightFXMusic` 266-268 | `gear` | `FXMusicJson`: gear 0 | 346 |
| 18 PixelCandle | 19 | `changeLightFXPixelCandle` 270-272 | `toneMode speed` (GCA names the first `hue`) | `FXPixelCandleJson`: toneMode 1, speed 50 | 370 |
| 19 PixelFire | 18 | `changeLightFXPixelFire` 274-276 | `toneMode speed` (GCA names the first `hue`) | `FXPixelFireJson`: toneMode 1, speed 50 | 376 |

- **`vH vL`.** With `option` 1 the builder writes `optionValue` as two bytes,
  high then low; otherwise `optionValue` as one byte and `FF` (for example
  GCA:246-256). The same rule as a colour block.
- **`gm` is not stored.** Every caller that sends it passes
  `option == 0 ? 50 : 100` (CEA:108, 114, 309, 441, 477); the model classes'
  own `gm` fields are not sent.
- **Lightning is sent transformed.** CEA:340 sends `frequency + 2` (0 when
  `frequency` is 19) and `twinkling + 1` (0 when `twinkling` is 10); so the
  initial values go out as frequency 19 and twinkling 8.
- **Colour-block effects** send `colorLength + 1` (4 with the initial 3,
  CEA:187, 227, 280) and, with no blocks, the header alone.
- **Where the initial values come from.** A light's stored state is created
  by `FixtureLightJson.initBelongAndJson`, which constructs each effect's model
  class with no arguments (FLJ:684-712), so the values above are what the app
  sends for an effect the user has not adjusted.
- **Rainbow** (`changeLightFXRainbow`, GCA:423-435, sub-type 19, no caller)
  has no `FxSymbolType`. Its data is `bb pt 13 pixelCount colorLength n speed
  direction` then the background `RainbowColorBlockBean` as `temperature pile
  hue sat brightness` (13 bytes in all), then each block as `temperature pile
  hue sat`, four bytes (`com/godox/agm/bean/RainbowColorBlockBean.java`).

### Register frames (`0xFC`, V3)

Layouts are given after `FC len`. `rw` is `GodoxReadWriteType` Read 0 / Write 1
(`com/godox/agm/GodoxReadWriteType.java:15-16`). The register protocol itself
is described in the next-but-one section.

| Order | Data | Meaning | Reply? | Builder | Caller |
|---|---|---|---|---|---|
| 3 Light | `03 01 01 03 ty vH vL` | control mode write | no | GCA:153-160 | FNMF:964 |
| 3 | `03 01 00 01` | control mode read; `n=1` with no byte; `type` arg ignored | yes | GCA:729-731 | FNMF:591 |
| 3 | `03 04 01 01 cd` | smoothness write | no | GCA:536-538 | FNMF:985 |
| 3 | `03 04 00 01` | smoothness read | yes | GCA:737-739 | FNMF:670 |
| 3 | `03 07 01 01 v` | motion-recognise write; `v = !isOpen ? 1 : 0` | yes | GCA:741-743 | CEA:461 |
| 3 | `03 07 00 01` | motion-recognise read | yes | GCA:754-756 | CEA:409, in `onRequestLightMotionRecognizeState` (CEA:399-410), called only when More settings opens ([below](#what-opening-more-settings-sends)) |
| 2 PitchAndSoft | `02 01 01 06 dir aH aL pt sH sL` | pitch-axis angle write | yes ($default) | GCA:495-509 | MCVM:509 |
| 2 | `02 02 01 03 dm dir dv` | pitch demarcate write | yes ($default) | GCA:511-513 | MCVM:524 |
| 2 | `02 04 01 02 dir sm` | pitch smoothness write | yes ($default) | GCA:515-517 | MCVM:531 |
| 2 | `02 04 00 01 dir` | pitch smoothness read | yes ($default) | GCA:733-735 | MCVM:263 |
| 2 | `02 05 01 03 ty vH vL` | soft-light parameter write | yes ($default) | GCA:519-526 | MCVM:538 |
| 2 | `02 05 00 01 ty` | soft-light parameter read | yes | GCA:758-760 | MCVM:492 |
| 2 | `02 03` | pitch status read: **no rw and no n**, frame `FC 05 02 03 25` | yes | GCA:825-827 | MCVM:246 |
| 5 Special | `05 00 01 02 bb tt` | selfie write; `brightness_point` is dropped | no | GCA:528-534 | CEA:447 |
| 5 | `05 01 01 02 00 00` | pixel reset | yes | GCA:821-823 | PLCM:384 |
| 5 | `05 01 01 02 05 nn` | pixel delete slot | yes | GCA:577-579 | PLCM:298 |
| 5 | `05 01 00 02 02 FF` | pixel current-slot read | yes | GCA:766-768 | PLCM:369 |
| 5 | `05 01 01 02 02 nn` | pixel toggle slot (mesh branch) | no | GCA:797-804 | PLCM:380 |
| 5 | `05 01 01 02 FF nn` | pixel "send complete", deprecated | no | GCA:784-786 | only from private PLCM:103-108, which has no caller |
| 7 Electronic | `07 mt 00 00 02` | accessory angle read; `n=2` with no bytes | yes | GCA:745-747 | CEA:381 |
| 7 | `07 mt st 00 01` | accessory state read, `st` 2 LinkState / 3 DemarcateState | yes | GCA:749-752 | CEA:395 |
| 7 | `07 mt 00 01 02 vH vL` | accessory angle write, `v = degree*60 + minute` | yes | GCA:788-791 | CEA:248 |
| 7 | `07 mt 01 01 01 d` | accessory demarcate write | yes | GCA:793-795 | CEA:239 |

Worked bytes: control-mode read `FC 07 03 01 00 01 23`; smoothness read
`FC 07 03 04 00 01 16`; accessory angle read (mt 0) `FC 08 07 00 00 00 02 0D`;
pixel current-slot read `FC 09 05 01 00 02 02 FF 19`; pixel reset
`FC 09 05 01 01 02 00 00 32`.

Both pixel toggle callers pass `gattControl = false`, so the GATT branch of
`onTogglePixelLightNumberFrame` is never taken (PLCM:380;
`…/pixel_light/bean/PixelIconItemBean.java:144`).

GATT frames (`BB …` on `fff0`/`fff3`) are listed under
[GATT FFF0 side channels](ota.md#gatt-fff0-side-channels).

## Every reply the app parses

All replies, from mesh opcode `0x0211F1` and from any non-mesh GATT notify,
reach one function, `SendDataCallback.onGodoxDataResponse(address, data)`
(SDC:112-246). The GATT path maps the connected node's MAC to its mesh address
and drops the frame if the MAC is not a known node; it applies **no service or
characteristic filter** (SDC:257-269; fan-out without UUID filter at
`com/base/mesh/api/main/MeshGattUtils.java:296-318`).

The dispatcher branches on byte 0 only:

| Byte 0 | Minimum length | Parsing | Delivered to | Lines |
|---|---|---|---|---|
| empty | — | dropped | — | SDC:115-118 |
| `0xAC` or `0xBB` | 6 | branch on `data[2]` (order type); see register protocol | per-address V1 / V2 callbacks | SDC:120-164 |
| `0xDF` | none checked | `type = [2]`, `reg = [3]`, payload `[4 .. len-2]` | the single `ActiveListenerReportCallback` | SDC:165-177 |
| `0xAF` | 8 | sub-dispatch on `data[1]` | firmware / MCU / open-PA callbacks | SDC:178, 204-245 |
| `0xA6` | 8 | battery | `BatteryPowerCallBack` | SDC:179-200 |
| anything else | — | silently dropped | — | SDC:178-203 |

### `AF 20`: BT version and PA value

- `bleVersion = bytes3ToInt(data[2], data[3], data[4])` and
  `pa = data[5]`, with 255 mapped to 0 (SDC:209-212).
- `bytes3ToInt` shifts **right**: `((b1 >> 16) & 255) | ((b2 >> 8) & 255) | b3`
  on unsigned bytes (SDC:68-70). The first two terms are always 0, so the
  version the app sees is `data[4]` alone.
- The reply is delivered only if the source address is a known node; a group
  source is logged and dropped (SDC:213-221).
- The consumer completes a one-shot deferred with `(version, paValue)` inside
  a 5000 ms `withTimeoutOrNull` (`…$getFirmwareVersion$2.java:63-75`; UFVM:557).

### `AF 30`: product and MCU version

- `productVersion = String.format(Locale.US, "%.2f", data[2] + data[3] / 100f)`
  and `versionMcu = String.valueOf(data[4])` (SDC:233-235). Both are unsigned.
- Known-node check as above (SDC:237-241).
- The only consumer uses `productVersion` alone:
  `round(parseFloat(productVersion) * 100)` (`…$getMcuVersion$2.java:71`).
  `versionMcu` (byte 4) reaches the callback and is then ignored
  (`…$getMcuVersion$2.java:61-76`). Timeout 5000 ms (UFVM:574).

### `AF 40`: PA opened

`OpenPaCallback.openPaComplete()` with no field parsed and **no address check**
(SDC:225-230). Any `AF 40` from any node satisfies the current wait.

### `A6`: battery

`state = [1]`, `hour = [2]`, `minute = [3]`, `option = [4] >> 7`,
`power = [4] & 0x7F` (SDC:184-188). Dropped if the source is not a known node
(SDC:190-194). The consumer marks low power as
`(power < 20 && state == 1 && option == 0) || (power < 2 && state == 1 && option == 1)`
(`MeshBatteryPowerHelperKt$onMeshBatterPowerObserver$1.java:150`). The
device-list battery view interprets two of the fields
(`com/godox/ble/mesh/ui/home/adapter/FixtureNodeTreeAdapter$mNodeItemListener$1.java`):

- `option` is the scale of `power`. With `option == 0` it is used as a
  percentage, and otherwise it is shown as `round(power / 3 × 100)` (`:77`),
  capped at 100 (`:78`).
- `state == 2` is passed as `isCharging` to
  `BatteryCanvasView.setBatteryLevel(level, isCharging, isAcPower)`.
  `isAcPower` is true when `state == 3` or the battery type is
  `ACDCExternal` (`:80-84`; `com/godox/common/view/BatteryCanvasView.java:406`).
  For the AC/DC battery types, `state == 3` shows the text "AC Power"
  (`:99`, `:101`).

The control screen's device list applies the same three tests
(`ui/fixture_control/adapter/FixtureControlListBinder.java:46-67`), and nothing
else reads `state`. The app gives no meaning to 0 or 1: the only use
of either is the `state == 1` term of the low-power rule above, and the view
draws 0 and 1 alike (not charging, not AC). What a light means by each value is
not in the app; see [../firmware/mcu/README.md](../firmware/mcu/README.md).

**Battery poll schedule.** Requests go 240 ms apart, skipping nodes whose model
has no battery or that are offline (`…$onMeshBatterPowerObserver$1.java:137-141,
169`). The sweep runs under `createTimerObserverJob`: 2 s initial delay, up to
30 s wait on the first round, then every 180 s
(`com/godox/ble/mesh/meshnetwork/MeshCommonKtxKt$createTimerObserverJob$1.java:132,
161, 200`).

### Single-slot callbacks

The firmware, MCU, battery and open-PA callbacks are each one field, replaced on
every request (SDC:35-38, 377-411). None of these replies is matched to its
request by anything other than byte 0 (and byte 1 for `AF`).

## What the app never reads or sends

- **No `A0`–`A5`, `A7`–`AA`, `AD` or `B0` reply is handled.** The dispatcher
  compares byte 0 against `AC`, `BB`, `DF`, `AF` (`-81`) and `A6` (`-90`) and
  nothing else (SDC:119-203). `GodoxOrder` defines only `FC`, `AC`, `DF`, `BB`
  (GO:17-20).
- **The app never requests a cache record other than `A6`.** `FD 01` is built
  in exactly one place, with end byte `A6` (GCA:551). No code builds `FD 01 … A0`
  or `FD 01 … A3`.
- **The app never sends `0xE0`.** The first bytes of every V2/V3 frame the app
  builds are `F0`–`F5`, `F7`–`FA`, `FC`, `FD`, `FE` (GCA:150-809), plus `BB` over
  GATT (GCA:568, 574, 763, 779, 800) and `CC` in the MCU OTA (MGMU:273, 303). No
  other class calls the mesh senders: the only `FDSMeshApi…sendData` call sites
  are GCA:119 and GCA:134, and the arbitrary-opcode overload
  `FDSMeshApi.sendData(address, opcode, responseOpcode, bytes)`
  (`FDSMeshApi.java:226-228`) has no caller in the app.
- **`B0` appears once, on NFC, not Bluetooth.** `NfcHandler` builds
  `B0 A0 FF` plus a sum-and-invert byte for a tag reset record
  (`com/godox/ble/mesh/ui/nfc/NfcHandler.java:105-108`; `JSONB.Constants.BC_FALSE`
  is `-80`).
- **No CRC check on receive** (SDC:112-246), and **no inbound de-duplication**:
  every delivered frame is dispatched.
- **Any other vendor opcode** is never routed to Godox code; only `0x0211F1` is
  registered (`com/godox/sdk/MeshApp.java:87`).

Whether a light retransmits a record until it sees `E0`, and what a light
answers to `FD 01 … A0`, are hardware questions: see docs/live/.

## Register protocol (`0xFC` / `0xAC`)

Requests are `FC len order …`; replies are `AC len order …` (or `BB len order …`
when they come back over GATT). The dispatcher treats `AC` and `BB` identically
(SDC:120).

### Order types and registers

| Enum | Values | Evidence |
|---|---|---|
| `GodoxOrderType` | PitchAndSoft 2, Light 3, Special 5, Electronic 7 | `com/godox/agm/GodoxOrderType.java:16-19` |
| `LightOrderRespAddressType` (order 3) | ControlMode 1, Smoothness 4, MotionSwitchRecognize 7 | `…/LightOrderRespAddressType.java:16-18` |
| `PitchAndSoftRespAddressType` (order 2) | DemarcateAndAngle 3, PitchSmoothness 4, SoftLight 5 | `…/PitchAndSoftRespAddressType.java:15-17` |
| `SpecialType` (order 5) | SelfieLight 0, PixelLight 1 | `…/SpecialType.java:16-17` |
| `MotionRequestState` (order 7) | Angle 0, LinkState 2, DemarcateState 3 | `…/MotionRequestState.java:16-18` |
| `PixelLightDataType` (order 5 reg 1) | Reset 0, Data 1, Toggle 2, Exchange 3, Change 4, Delete 5, Speed 6, SumCheck `0x80`, RequestNumberEnd `0xFF` | `…/PixelLightDataType.java:20-28` |

Order 2 registers 1 (pitch angle) and 2 (pitch demarcate) have no enum
constant; the builders write them as literals (GCA:496, 512).

### Reply layouts, as the dispatcher slices them

```
V1 (order 2, 3, 5):  [0] AC|BB [1] len [2] order [3] reg        [4] rw  [5..len-2] body  [len-1] crc
V2 (order 7):        [0] AC|BB [1] len [2] order [3] motionType [4] reg [5] rw [6..len-2] body
```

- V1: body = `data[5 .. len-2]`, so `body[0]` is the count byte `n`. Every
  `GodoxV1Callback` registered for the **source address** receives
  `(address, order, reg, rw, body)` (SDC:127-143).
- V2: body = `data[6 .. len-2]`, delivered as
  `(address, order, motionType, reg, rw, body)` (SDC:145-161).
- Any other order type is dropped (SDC:163). A reply from an address with no
  registered callback is dropped (SDC:125, 133, 151).
- **Matching is by address only.** Callbacks are stored under
  `"<address>_<purpose>"`, purposes `ui`, `polling`, `more`, `motion`
  (`com/godox/agm/callback/GodoxCallbackPurpose.java:22-25, 37-44`), and every
  callback for the address sees every reply. Registering the same purpose again
  replaces the previous callback (SDC:387-401). There is no sequence or
  transaction id.
- **No app-level timeout on most register reads.** A read that gets no answer
  is left to the queue's resend (see the transport summary); the screens keep
  their state until a reply arrives. The exceptions found: accessory "return to
  centre" arms a 15 s `GodoxTimer` and toasts a timeout
  (`com/godox/ble/mesh/ui/fixture_control/mode/ElectronicControlFragment.java:1248-1280`), and the
  pixel reset shows a wait dialog with `TIMEOUT_MILLS = 23000`
  (`com/godox/ble/mesh/constant/Constants.java:84`;
  `com/godox/ble/mesh/ui/home/mainbase/BaseMainDiagramProjectFragment.java:2318-2319`).
- **Three readers share one key.** The More-settings control-mode and
  smoothness readers (FNMF:576, 655) and the motion-recognise reader (CEA:401)
  all register under purpose `MORE_SETTINGS`, key `"<address>_more"`
  (`com/godox/agm/callback/GodoxCallbackPurpose.java:24, 43`), and a registration replaces the
  previous one (SDC:390-391). Whichever registered last receives every reply
  for that address under that key. Each registration carries only the slots
  its caller fills; the motion-recognise one fills only the motion-recognise
  slot, the others passing `null` (CEA:399-410). How More settings sequences
  these reads is the next section.
- Crash paths from short frames (read from the code, not exercised): a 6-byte
  `AC` with order 7 allocates `byte[-1]` (SDC:146); the V1 2/3 and 2/4 readers
  read `body[0]` before their length guard (GCA:613, 621).

### What opening More settings sends

Opening a light's More-settings screen is the one place the app reads the
registers and pushes stored state on its own. `initDataForFixture` builds a
flag word from the model's catalogue fields (FNMF:765-860; the fields are
under [Per-model option lists](#per-model-option-lists)):

| Condition (in this order) | Effect on `stateFlag` (field, starts 0) | Row shown | Lines |
|---|---|---|---|
| `attachmentSupport` | `\|= 5` | attachment-recognise switch | FNMF:769-772 |
| `smoothness` non-empty | **`= 1`** (an assignment: clears the 4 set by `attachmentSupport`) | smoothness | FNMF:794-798 |
| `controlMode` **and** `frequency` both non-empty | `\|= 2` | control mode and frequency | FNMF:804-816 |
| `fanSpeedModes` non-empty | `\|= 4` (whether or not the stored `fanMode` is one of the codes; the loop only finds the row to mark) | fan | FNMF:822-843 |

It then calls `synchronizeDeviceCurrentState(stateFlag, address)`
(FNMF:853-860, launched at FNMF:989-990). The coroutine,
`FixtureNodeMoreFragment$synchronizeDeviceCurrentState$1.invokeSuspend`, does
not decompile normally; its fallback listing (`FB
com.godox.ble.mesh.ui.home.more.FixtureNodeMoreFragment$synchronizeDeviceCurrentState$1`,
method at `:213-404`) reads:

1. If remote help is active (`RemoteHelpState.SupportRemoteHelp`), return
   without sending anything (`:247-253`). Otherwise show the wait spinner
   (`:254-265`).
2. If bit 0 is set, request smoothness (`FC 07 03 04 00 01`, `:266-273`);
   otherwise, if bit 1 is set, request control mode (`FC 07 03 01 00 01`,
   `:274-282`). With both bits set, the control-mode read is issued from the
   smoothness reply's callback, and only if the flag still has bit 1
   (`gainSmoothnessParam$lambda$33`, FNMF:678-683).
3. If `stateFlag & 5` is non-zero, wait 240 ms if step 2 sent a read (0 ms
   otherwise), then request motion-recognise state (`FC 07 03 07 00 01`) through
   `CEA.onRequestLightMotionRecognizeState` (`:287-322`). The mask is bits 0
   **and 2**, so this read goes to every model with a smoothness list, a fan
   list or attachment support, not only to attachment lights. Its reply is
   shown only if the screen has the attachment row (FNMF:930-957).
4. If bit 2 is set and the stored `fanMode` is not −1, wait 240 ms if anything
   was sent before (0 ms otherwise), then send `F5` with the stored `fanMode`
   (`:332-378`; `setFanSettingParamV2`, FNMF:968-975). The code is sent as
   stored, not checked against the model's list.
5. Wait 1000 ms and hide the spinner (`:380-401`).

Replies update the screen's rows only; nothing is written to the stored state.
The steps share the `"<address>_more"` key, and the reader registered last
wins: the motion-recognise registration in step 3 replaces the smoothness or
control-mode reader registered in step 2, so a step-2 reply that arrives after
it (more than 240 ms after the request) meets a callback with no slot for it
and is dropped. A dropped smoothness reply also means the chained control-mode
read is never sent; a control-mode read that is sent registers its own reader
and in turn replaces the motion-recognise one. Whether a light answers within
240 ms is a hardware question: see docs/live/.

Worked cases, from the table: a model with only a fan list gets
motion-recognise read, 240 ms, `F5` (if a fan was ever picked). A model with
smoothness and control mode gets smoothness read, 240 ms, motion-recognise
read, and control-mode read only if the smoothness reply came first; a stored
fan code follows 240 ms later if the model also has a fan list.

### Per-model option lists

The codes the More-settings screen sends are not constants in the code: they
are fields of the model's product record, `LightDeviceBean`
(`com/godox/ble/database/table/LightDeviceBean.java:30-59`). The app fetches
the records from `GET /godox/api/productV2/getProduct` and deserialises the
response straight into `List<LightDeviceBean>`
(`com/godox/ble/mesh/api/ApiService.java:203-204`), keeps them in ObjectBox,
and looks a model up by radio id (`BMH.getLightParam`, BMH:706-712). If the
fetch fails and the box is empty, it loads the same shape from the copy
bundled in the APK, `assets/product.json` (212 records;
`com/godox/ble/mesh/CommonConfigLoadApi.java:103-127`, called from
`ConfigLoadApiKt$getProductDataAndInsertDb$1.java:39-44`). The same fields,
from the live API, are in `ir/product-catalogue.json`.

| Field | Shape | What the app does with it |
|---|---|---|
| `fanSpeedModes` | list of `OptionDTO` `{code, nameEn, nameZh, …}` (`LightDeviceBean.java:181-190`) | fan row; the picked `code` is stored as `fanMode` and sent as `F5 code` (FNMF:526-545, GCA:182-184) |
| `controlMode` | list of `OptionDTO` | control-mode row, shown only with a non-empty `frequency`; the picked `code` is `ty` in `FC 0A 03 01 01 03 ty vH vL` (FNMF:550-571, GCA:153-160) |
| `frequency` | list of `OptionDTO` | the same row; the picked `code` is the 16-bit `vH vL` |
| `smoothness` | list of `OptionDTO` | smoothness row; the picked `code` is sent as `FC 08 03 04 01 01 cd` (FNMF:521, 981; GCA:536-538) |
| `attachmentSupport` | boolean | attachment-recognise switch (`FC … 03 07 …`) |
| `dimmingCurveMode` | int | 1: curve row on the CCT screen; 2: curve row in More settings ([V2 notes](#v2-frames-8-bytes)) |
| `electricControl` | list of `RelevanceDTO` `{radioId, productName, category, id, …}` (`com/godox/ble/mesh/bean/motion/RelevanceDTO.java:14-17`) | the accessory tab (mode 17) exists only when this is non-empty (MVM:1025-1027); the accessory sweep polls only such models ([below](#accessory-sweep)) |

The codes in the bundled `assets/product.json` (count of products per list):

| Field | Code lists (products) | `nameEn` per code |
|---|---|---|
| `fanSpeedModes` | `1,0,4,3` (74), `1,0,2,3` (6), `1,0` (2), `0,4,3` (1) | 0 OFF, 1 Automatic, 2 Lowspeed, 3 Highspeed, 4 Mediumspeed |
| `controlMode` | `0,1,2` (6), `0,1` (2), `0` (1) | 0 Normal, 1 Low End, 2 Highspeed |
| `frequency` | `0..10` (9, the same 9 as `controlMode`) | 0 Default, 1–10 the number |
| `smoothness` | `0,1,2` (9), `1,2` (2) | 0 Default, 1 Smooth, 2 OFF |
| `electricControl` | non-empty for 12 | accessories listed: `ZB03` + `GF18M` (8), `AD21` (2), `AD11` (2) |
| `attachmentSupport` | true for 7 | |
| `dimmingCurveMode` | 0 (127), 1 (85) | |

The names are what the screen shows; the app does not otherwise interpret the
codes. Record fields that `LightDeviceBean` does not declare, among them
`dimmingCurve`, `accessorySupport` and `fanGear`, are dropped when the record is
deserialised and play no part in the app. What a light does with each code is not in the app.

### Catalogue code tables

Four catalogue fields are codes the app turns into screens, frames or names.
English strings are from `resources.arsc` (`res/values/strings.xml`).

**`modeType` → mode tabs.** `MainViewModel.getSceneModeTypeList` (MVM:981-1041)
walks the model's `modeType` strings and adds a tab for each code it knows:

| Code | Tab (string) | Condition |
|---|---|---|
| 1 | CCT (`word_scene_type_1_cct`) | — |
| 4 | HSI (`word_scene_type_4_hsi`) | — |
| 5 | RGB (`word_scene_type_5_rgb`) | `!isNoRgb` |
| 6 | Color Filter (`word_scene_type_6_color_chip`) | `!isNoColorChip` |
| 7 | XY (`word_scene_type_7_xy`) | — |
| 9 | FX (`word_scene_type_9_system_fx`) | `!isNoEffect` |
| 16 | SELFIE (`word_scene_type_16_cct_selfie`) | `colorTemp.selfieMin != selfieMax` |
| 17 | E-Motion (`word_scene_type_17_electronic_control`) | `electricControl` non-empty and remote help not active |
| 1000 | My Fixtures (`word_scene_type_special_1000_pixel_my_data`) | — |
| 1001 | System Library (`word_scene_type_special_1001_pixel_system_data`) | — |
| 1002 | Custom (`word_scene_type_special_1002_pixel_studio_data`) | — |

Any other code, 8 among them, gets no tab. Strings exist for codes 2, 3, 8
and 10–15 (`word_scene_type_8_color_picker` "Color Picker", for example), but
no branch of the method uses them.

**`rgb` → channel layouts.** `ConfigConstKt.allRgbModes`
(`com/godox/ble/mesh/ui/home/ConfigConstKt.java:53`):

| Code | Layouts |
|---|---|
| 1 | RGBW |
| 2 | RGBW, RGBWW, RGBACL |
| 3 | RGBW, RGBWW |
| 4 | RGBW, RGBACL |
| 5 | RGBWW |
| 6 | RGBWW, RGBACL |
| 7 | RGBACL |

`findIntersectRgbModeByBitOp` (`ConfigConstKt.java:469-511`) encodes the same
table as bits (RGBW 1, RGBWW 2, RGBACL 4) to intersect a group's codes
(CCU:190-194). The RGB screen's layout tab is `RgbModel.type`, 0 RGBW, 1
RGBWW, 2 RGBACL (`MODE/RgbModeFragment.java:494-501`); the method that builds a
model's tabs, `initRgbAdapterList`, is not decompiled
(`MODE/RgbModeFragment.java:474`).

**Effect ids → names.** `ConfigConstKt.findFxIconOrNameRes(i, effectVersion, …)`
(`ConfigConstKt.java:217-376`) returns the name string. The older effect screen
passes the catalogue id (`MODE/FxOldModeFragment.java:208-209`) and the method
switches on it; the newer screen passes the id minus one
(`MODE/FxModeFragment.java:243-244`) and the method switches on `i + 1`. Both
tables are therefore keyed by the catalogue id:

| Id | `effectVersion` 0 (`OldVersion`) | `effectVersion` 1 (`NewVersion`) |
|---|---|---|
| 1 | RGB Cycle | RGB Fade |
| 2 | Flash Light | RGB Flow |
| 3 | Party | RGB Chase |
| 4 | Lightning | RGB Cycle |
| 5 | Broken Bulb | Party |
| 6 | TV | Flash Light |
| 7 | Candle | Lightning |
| 8 | Fire | Cloudy |
| 9 | Firework | Broken Bulb |
| 10 | Police Car | TV |
| 11 | Firetruck | Candle |
| 12 | Ambulance | Fire |
| 13 | Music | Firework |
| 14 | SOS | Explosion (`word_fx_type_bomb_strom_light`) |
| 15 | Strong Light | Welding |
| 16 | — | Police Car |
| 17 | — | SOS |
| 18 | — | Music |
| 19 | — | Px Candle |
| 20 | — | Px Fire |

`EffectVersion` is `OldVersion` 0, `NewVersion` 1
(`com/godox/ble/mesh/ui/home/EffectVersion.java:19-20`). On the older frame the
symbol sent is the id minus one (CEA:352); on the newer, id minus one is the
`FxSymbolType` that picks the builder
([`F7` parameters per sub-type](#f7-parameters-per-sub-type)).

**Gel `referenceType` → sub-brand code.** `ColorChipJson.getSubBrandCommand()`
does not decompile; its instruction dump (`modelfixture/ColorChipJson.java:239-328`)
returns 0 when the chip's brand has no `/`, and otherwise switches on the part
after the `/`:

| `referenceType` | Code |
|---|---|
| `CAL.`, `COLOR.` | 1 |
| `SPC.`, `600` | 2 |
| `CINE.`, `COS.` | 3 |
| `700` | 4 |
| anything else, `COR.` included | 0 |

The brand code is 1 for `L-GEL` and 0 otherwise
(`modelfixture/ColorChipJson.java:190-192`), and the 10-byte `F8` carries the
sub-brand code as `bt` (CEA:197-198).

### Accessory sweep

`MeshElectronicMotionStateHelperKt$onMeshElectronicMotionStateObserver$1.invokeSuspend`
does not decompile; its fallback listing (`FB
com.godox.ble.mesh.meshnetwork.MeshElectronicMotionStateHelperKt$onMeshElectronicMotionStateObserver$1`,
method at `:122-190`) walks every mesh node and, for each one whose model
record (`:212-216`) has a non-empty `electricControl`, that has a stored
row, and whose node state is not −1 (offline) (`:226-242`), calls
`CEA.onIndependentRequestElectronicMotionState(address, fixtureType,
LinkState, …)` with the stored accessory type (`:243-267`), then waits 240 ms
(`:292-293`). It sends nothing if `meshNetworkWorkingNow` is set when it
starts (`:163-168`), and skips a node if the flag is set when that node's turn
comes (`:250-256`). `CEA.onIndependentRequestElectronicMotionState` sends the soft-light
parameter read with type 2 (`FC 08 02 05 00 01 02`) for a soft-light accessory
and the order-7 link-state read (`FC 08 07 mt 02 00 01`) otherwise (CEA:318-335). The
sweep runs under `createTimerObserverJob` (`com/godox/ble/mesh/AppViewModel.java:612-614`),
the timer helper the battery poll also uses.

### How the V1 callback decodes bodies (GCA:581-671)

`hl(a, b)` is `ByteUtil.hlBytesToInt`, `(high << 8) | (low & 255)` with a
signed high byte, so a signed big-endian 16-bit value
(`com/godox/agm/ByteUtil.java:46-48`); `u()` is unsigned.

| rw | Order / reg | Guard | Decoded |
|---|---|---|---|
| 1 (write ack) | any | — | `onCommonSettingResponse(addr, order, reg)`; for 5/1 with `body.length > 1` also `pixelWriteParser(body)` (GCA:592-606) |
| 0 | 2/3 DemarcateAndAngle | `length > 7` | `hl(b1,b2)`, `u(b3)`, `hl(b4,b5)`, `u(b6)`, `u(b7)` (GCA:612-618) |
| 0 | 2/4 PitchSmoothness | `length > 2` | direction `u(b1)`, smoothness `u(b2)` (GCA:620-626) |
| 0 | 2/5 SoftLight | `length > 3` | type `u(b1)`, value `hl(b2,b3)` (GCA:628-636) |
| 0 | 3/1 ControlMode | `length > 3` | mode `u(b1)`, frequency `hl(b2,b3)` (GCA:651-656) |
| 0 | 3/4 Smoothness | `length > 1` | code `u(b1)` (GCA:658-663) |
| 0 | 3/7 MotionSwitchRecognize | `length > 1` | `u(b1)`; the consumer treats 0 as enabled (CEA:92-95) |
| 0 | 5/1 PixelLight | `length > 1` | `pixelColorReadParser(body)` (GCA:639-649) |
| any | 5/0 SelfieLight | — | ignored (GCA:598, 640) |

The pitch status fields are consumed as horizontal degree/minute, pitch
degree/minute and a demarcate byte; values 2 and 3 of that byte clear the
"pitch up" flag (MCVM:398-411).

### How the V2 callback decodes bodies (GCA:673-727)

| rw | reg (`frame[4]`) | Decoded |
|---|---|---|
| 1 | any | `onCommonSettingResponse(addr, order, reg)` (GCA:680-685) |
| 0 | 0 Angle, `body.length <= 2` | reported as state 0 (GCA:690-698) |
| 0 | 0 Angle | `v = hl(b1,b2)`; degree `v / 60`, minute `v % 60` (GCA:699-707) |
| 0 | 2 LinkState | `u(b1)` to the state callback (GCA:709-716) |
| 0 | 3 DemarcateState | `u(b1)` to the same state callback (GCA:718-723) |

Reads require `order == 7` and `body.length >= 2` (GCA:687-689).

### Pixel parsers

`pixelColorReadParser` (`com/godox/agm/GodoxCoverUtil.java:208-256`), on
`body` with `N = body[0]`:

- `null` if the body is empty, shorter than `N + 1`, or `N < 2` (`:210-217`).
- `N <= 2`, or `body[1]` is Toggle or `0xFF`: success, `dataType = body[1]`,
  `number = body[2]` (`:218-222`).
- `body[1] == 0x80` (SumCheck): success iff `body[3] == 1` (`:223-225`).
- Otherwise, with `N >= 7`: `number, effectType, speed, frameSize, frame, bag`
  from `body[2..7]`, then RGB level triples from `body[8]` while the index is
  below `N`; each level `L` maps to `round(L * 255 / 6)` (`:230-255`, `:156-158`).

`pixelWriteParser` (`GodoxCoverUtil.java:258-284`) decompiles to an empty
`switch`; its fallback listing (`FB com.godox.agm.GodoxCoverUtil`, method at
`:608-901`) reads, on `body` with `N = body[0]` (unsigned):

- Empty body, `body` shorter than `N + 1`, or `N` outside 2–8: a failed
  result with `dataType` 255 (`:613-628`, `:630-650`, `:669-683`).
- Otherwise the fields are `body[1 .. N-1]`, in the order `dataType`,
  `number`, `effectType`, `speed`, `frameSize`, `frame`, `bag`, as many as fit,
  and success is `body[N] == 1` (`switch` at `:659-668`; `N = 8`, all seven
  fields, at `:684-719`; `N = 2`, `dataType` alone, at `:875-898`). A field the body does not reach
  takes the constructor default: `number` 0, `effectType` 0, `speed` 1,
  `frameSize` 1, `frame` 0, `bag` 0
  (`com/godox/agm/bean/PixelColorWriteParser.java:31-33`).

## `0xDF` reports

- **Frame**, as sliced by the dispatcher: `DF len type reg payload… crc`, with
  the callback's `data = frame[4 .. len-2]` (SDC:165-177). There is no `rw`
  byte. The length is not checked: a frame shorter than 5 bytes allocates a
  negative array (SDC:166).
- **One consumer.** `MainViewModel` registers itself in its constructor
  (MVM:166); the slot holds one callback (SDC:372-375).
- **Guard.** `MainViewModel.onReportCallback` acts only when
  `data[0] > 0 && type == 5 (Special) && reg == 1 (PixelLight)` (MVM:1244).
  Every other report is ignored. There is no length check before `data[1]` and
  `data[2]` are read.

| `data[1]` | Action |
|---|---|
| 0 Switch | Find the reporting address in the current project tree; return if absent. `on = (data[2] == 0)`. For every online, non-pixel light in the project, set the stored switch state and persist it; post a list refresh and a toast (MVM:1256-1298). **No command is sent.** |
| 1 ChangeNumber | Post `(address, data[2])` to the effect-number LiveData (MVM:1250-1253). |
| other | Post `(reg, data)` to `pixelLightReportCallLiveData` (MVM:1248), which has no observer (`com/godox/ble/mesh/AppViewModel.java:96, 122, 393` are its only references). |

`ReportPixelDataType` is Switch 0, ChangeNumber 1
(`com/godox/agm/ReportPixelDataType.java:16-17`). Whether and when a light
emits `DF` is a hardware question: see docs/live/.

## Open items

Questions the decompiled app does not answer yet.

- **What the soft-light and demarcate values mean to an accessory.** The app
  names the soft-light parameter types, `SoftLightType` Haze 0, Freq 1, Model 2,
  LightReduction 3 (`com/godox/ble/mesh/ui/motion/soft/SoftLightType.java:18-21`;
  sent by MCVM:338-347), and reads type 2 as the accessory's link state
  (CEA:321-329). It sends the pitch demarcate byte `dm` as 0, 1 or 2 with a
  value of 1, or `!isPitchUp` for `dm` 1 (MCVM:279-285), and the accessory
  demarcate from `ElectronicControlJson.demarcate` (CEA:237-239). Beyond these
  names, nothing in the app says what a value does.
