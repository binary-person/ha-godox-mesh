# Which Godox lights this integration can support

Scope question: this integration was tested against an SL200III Bi and an
SL60II Bi (and upstream against a UL60Bi Lite), but the Godox Bluetooth-mesh
protocol is shared across a large product range.
This documents how far the integration reaches today, what each other model would
need, and how that intersects the firmware-patch work in
[bt-chip.md](../../firmware/bt-chip.md).

Two independent axes:

- **Control** (turn on/off, set brightness and colour temperature) — works over
  stock firmware, because the mesh chip forwards control commands to the MCU.
- **Readback** (report live brightness/CCT) — works on **stock** firmware on
  lights whose MCU writes its state into the status records: on both lights
  tested, for brightness and commanded colour temperature. What a light reports
  depends on its MCU family, from every command and panel change to nothing at
  all ([Readback support](#readback-support)), and no BLE patch changes that.

## The protocol is the same on every mesh light
<!-- derives-from: TR-01 @1b694a97ea -->
<!-- derives-from: TR-05 @d7b1f1d4df -->

All <!-- counts:mesh_products -->190<!-- /counts --> Bluetooth-mesh Godox products — across all three BLE chips (LK8620,
LK8720, LK8728B) — speak the identical vendor protocol: company `0x0211`, model
`0x0000`, the V2 8-byte frame with the same CRC8. The mesh chip's dispatch was
disassembled on all three and is structurally identical: it answers only the
status and version queries (`0xFD`) itself, remembers who sent a register frame
(`0xFC`) before forwarding it so that the MCU's answer can be routed back, and
**forwards every control command (`0xF0` set-CCT, `0xF3` effect, `0xF5` fan,
`0xFE` power) to the MCU unchanged** ([protocol.md](../protocol.md) TR-01,
TR-05).

So the control path this integration already uses is not SL200III-specific. It
is the same bytes on every Godox mesh light. What differs between models is not
the protocol but the *capabilities* — colour-temperature range, whether the
light is full-colour, effect count, fan, battery.

## Control support

The integration drives brightness and colour temperature on **any** of the <!-- counts:lights -->186<!-- /counts -->
mesh lights, with the range and colour mode taken from a per-model capability
table rather than hardcoded.

| Model class | Count | How it presents |
|---|---|---|
| Bi-colour | <!-- counts:cct_range -->159<!-- /counts --> | colour-temperature control over the model's own range |
| No colour-temperature range | <!-- counts:no_cct_range -->27<!-- /counts --> | no colour-temperature slider: <!-- counts:fixed_5600 -->25<!-- /counts --> fixed at 5600 K (brightness only), plus the CL10 (colour only) and the LT1 (pixel modes only) |

(Of the <!-- counts:mesh_products -->190<!-- /counts --> mesh products, <!-- counts:lights -->186<!-- /counts --> are lights in the shipped capability table; the
other <!-- counts:mesh_accessories -->4<!-- /counts --> are motorised accessories — the AD00-01/AD00-02 soft-light modifiers,
AD88 and LF100MPY — which report no colour temperature and are not exposed as
lights.)

The bi-colour ranges present among mesh products, all handled from the table:

<!-- counts:cct_ranges -->
```
2800-6500  ×63     1800-10000 ×60     2000-10000 ×8
2500-8500  ×8      2500-10000 ×6      2700-6500  ×5
2700-8500  ×3      2800-10000 ×3      3200-5600  ×3
```
<!-- /counts -->

### What full support needs — the CCT range is data-driven (done)

The colour-temperature range and daylight-vs-bi-colour decision are per model,
from a bundled capability table
(`custom_components/godox_mesh/ir/capabilities.json`, generated from the live
product catalogue in `ir/product-catalogue.json`) keyed by `radioId`. The config flow asks which model the light is
and the entity builds its controls from the lookup: the model's real Kelvin
range, or `ColorMode.BRIGHTNESS` for a fixed-daylight light. An unknown model
falls back to a safe 2800–6500 K colour-temperature light. Adding a model is a
new table row, not new code. The node-address allocator strides by the
two-element node size, so a second light on one network does not land on the
first light's element 1.

### What each model gets

Everything below is decided per model from Godox's own catalogue, chiefly its
`modeType` list — the same field the vendor app uses to decide which control
screens to show. Counts are out of the <!-- counts:lights -->186<!-- /counts --> mesh models in the table.

| Capability | Models | Entity |
|---|---|---|
| Colour temperature | <!-- counts:cct_range -->159<!-- /counts --> | `light`, `color_temp` |
| No colour temperature | <!-- counts:no_cct_range -->27<!-- /counts --> | `light`, `brightness` or a colour mode |
| Hue / saturation (HSI, `0xF1`) | <!-- counts:hsi -->86<!-- /counts --> | `light`, `hs` |
| Direct channels (RGBW, `0xF2` / `0xF9`) | <!-- counts:rgb -->81<!-- /counts --> | `light`, `rgbw` (`rgbww` is supported in code, but no current model lists it) |
| Effects | <!-- counts:effects -->177<!-- /counts --> | `light`, effect list |
| Effect gear | <!-- counts:effects -->177<!-- /counts --> | `number` |
| Lighting gels (`0xF4` / `0xF8`) | <!-- counts:gels -->70<!-- /counts --> | `select` |
| Green/magenta tint | <!-- counts:tint -->83<!-- /counts --> | `number` |
| Dimming curve (`0xF0` byte 4) | <!-- counts:dimming_curve_lights -->75<!-- /counts --> | `select` |
| Fan speed (`0xF5`) | <!-- counts:fan -->73<!-- /counts --> | `select` |
| Battery charge | <!-- counts:battery -->25<!-- /counts --> | `sensor` |
| Brightness in tenths of a percent | <!-- counts:tenths -->53<!-- /counts --> | carried in the `light` commands |

Three parts of that table turn on distinctions the catalogue does not spell out:

- **Colour temperature** is offered when a model's range spans more than one
  value (`min_kelvin != max_kelvin`), not from `modeType`. The catalogue lists
  `cct` for <!-- counts:lists_cct_mode -->183<!-- /counts --> models, but <!-- counts:fixed_5600 -->25<!-- /counts --> of those are fixed at 5600 K and get no slider,
  and the RF1 has a range without listing `cct`: 183 − 25 + 1 = 159.

- **Colour** is built by dedicated frames — `build_hsi_command` (`0xF1`) and
  `build_rgbw_command` (`0xF2`/`0xF9`) — not the generic `build_v2_command`.
  <!-- counts:hsi -->86<!-- /counts --> models offer HSI.
- **Effects come in two generations.** `effectVersion` 0 takes the eight-byte
  `0xF3` command; `effectVersion` 1 — **<!-- counts:effects_f7 -->122<!-- /counts --> of the <!-- counts:effects -->177<!-- /counts --> models with effects** —
  takes a V3 frame on `0xF7` whose third byte is a per-effect *selector that is
  not the symbol* (Flash is symbol 5 but selector 0; FX-01). Those models report
  `gear: 0` for every effect, so the step count does not apply to them; their
  speed is a 0–100 value in the V3 frame, on the effects that have one
  (Lightning, Police Car, SOS and Music have none).

### Colour modes

A model is given exactly the colour modes its catalogue lists, with one
entry-level choice on top. <!-- counts:xy -->40<!-- /counts --> models accept a CIE xy command (`0xFA`), and
every one of them also accepts HSI — so by default they get hue/saturation and
direct channels, and `xy_color` sent to the light is converted by Home
Assistant (accurately: the round trip is within 0.001 in xy across the useful
region).

The **Use CIE xy** option in the entry's settings swaps that. It has to be a
swap rather than an addition, because Home Assistant resolves a colour wheel's
`hs_color` against RGB, then RGBW, then RGBWW, and only then XY: a light
advertising any of those alongside XY would never reach its xy command from the
dashboard at all. With the option on, the light advertises `{color_temp, xy}`
only, the wheel's `hs_color` is converted to xy by Home Assistant and sent
natively, and two `number` entities give exact coordinate entry — which is the
real point, since Home Assistant's frontend has no way to type one.

`RGBACL` — red/green/blue plus amber, cyan and lime — has no Home Assistant
colour mode. No model in the catalogue offers it without also offering `RGBW`,
so nothing is lost today; a future model that did would still get HSI.

### Complete audit against the vendor app's command surface
<!-- derives-from: docs/traceability/gaps.md#builders-and-parsers-no-controller-method-calls-3 @7685a654ba -->
<!-- derives-from: ST-11 @1486b88e70 -->
<!-- derives-from: docs/consolidated/vendor-app-vs-integration.md#dimming-curve @6c2a3dfa30 -->

`GodoxCommandApi` exposes 75 public methods. Six are callback plumbing and four
are marked `@Deprecated` by Godox itself (`changeBrightnessOffset`, whose own
comment says it has no effect; `changeElectricFan`, superseded by its V2;
`onSendPixelLightFrameComplete`; and `onChangePixelLightNumberSpeed`, "the
hardware does not do this yet"). Of the 65 that remain, everything is
implemented except the rows below.

| Command(s) | Models | Why not |
|---|---|---|
| `openPaUpgrade` | 62 (LK8720) | `FD 04`. The app sends it only before a Bluetooth OTA and only when the light's PA value is 1 ([ota.md](../../apk/ota.md#ordering-of-fd-04-and-the-two-otas)). Only the LK8720 image answers it (`AF 40`), and on LK8720 it opens a second OTA gate, separate from the mesh-login gate in [ota-login-gate.md](../../firmware/flashing/ota-login-gate.md); LK8620 and LK8728B drop it ([bt-chip.md §10](../../firmware/bt-chip.md#fd-04-on-lk8720-only)). The integration does not flash firmware, so nothing here needs to send it. |
| `enableGodoxGattAgreementNotify`, `sendGodoxGattAgreementData` and 8 pixel methods | 1 | The LT1's bulk-data path, a raw GATT write on `fff0`/`fff3` rather than a mesh PDU. Library-only. |
| 8 motion / electronic methods | <!-- counts:electronic_control -->12<!-- /counts --> | Drive an accessory's motors -- angle, calibration, smoothness -- not the light. That is a `cover` for a different device. |
| `changeLightXYEx` gamut byte | <!-- counts:xy -->40<!-- /counts --> | **The app never calls it.** `build_xy_command` accepts `color_gamut` for a caller who knows better; no catalogue field says which gamut a model wants. |
| `changeLightFXRainbow` | ? | **The app never calls it** either, and Rainbow has no `FxSymbolType` entry, so nothing says which models offer it. `build_fx_rainbow_command` exists but nothing sends it: it shares selector 19 with Pixel Candle and is told apart only by frame length, so guessing wrong runs the wrong effect. |

Everything else is implemented: `changeControlModeParam` and
`changeSmoothnessParam` as `select` entities on the <!-- counts:control_modes -->10<!-- /counts --> and <!-- counts:smoothness -->12<!-- /counts --> models that list
them, `onLightMotionRecognize` as a `switch` on the <!-- counts:attachment -->7<!-- /counts --> with `attachmentSupport`,
`changeSelfieModeParam` as a colour-temperature range swap on the <!-- counts:selfie -->2<!-- /counts --> models with
a second range, the colour-temperature screen's dimming curve (`changeLightCCT`'s
curve byte) as a `select` on the <!-- counts:dimming_curve_lights -->75<!-- /counts --> models whose catalogue offers it — with
a *Light's own curve* option, the default, in which every `F0` carries `FF` and most
lights keep their own curve (not SL RF lights, which reset to linear; ST-11) —
and `getMcuVersion` as `GodoxController.request_mcu_version`.
`changeLightRGBWEx` exists as `build_rgb_ex_command`, but no controller method
sends it yet ([gaps](../../traceability/gaps.md#builders-and-parsers-no-controller-method-calls-3)).

### The app has no live state readback at all
<!-- derives-from: ST-10 @abe45607fc -->
<!-- derives-from: docs/apk/state.md#what-updates-the-stored-state-from-the-light @3d3ad3da1e -->

The app sends `0xFD` four times: data byte 1 with the `0xA6` end byte
(battery), byte 2 (BLE version), byte 3 (MCU version) and byte 4 (the
LK8720 OTA gate, only before a Bluetooth OTA on a light whose PA value is 1). It **never** asks for the `0xA0` record -- the live brightness and
colour temperature this integration polls.

Nor does it get the information pushed. `SendDataCallback.onGodoxDataResponse`
decodes exactly three V2 replies: `0xA6` battery, and `0xAF` sub-types `0x20`
(BLE version), `0x30` (MCU version) and `0x40` (the LK8720 OTA gate opened by
`FD 04`). There
is no handler for `0xA0`, and none for the `0xB0` event. The `0xDF`
(`GodoxOrder.Report`) path does exist, but `MainViewModel.onReportCallback`
gates it to `GodoxOrderType.Special` + `SpecialType.PixelLight`: it carries a
pixel light's switch state and playing effect number, nothing else, and the
LT1 is the only model that can send one.

So the app shows what it last stored — which includes edits made while it
believed the light was off, and never a change made on the light's own panel
(ST-10). The only things from a light that change what it stored are a
motorised accessory's angle readback and a pixel light's `DF` switch report,
which sets the power flag of every online non-pixel light. Polling the `0xA0` record is something this integration
does that the vendor app cannot.

### Not implemented, and why
<!-- derives-from: docs/consolidated/vendor-app-vs-integration.md#effects @275372b098 -->
<!-- derives-from: docs/consolidated/vendor-app-vs-integration.md#gels @0652d50d9a -->
<!-- derives-from: docs/consolidated/vendor-app-vs-integration.md#keeping-state @28379c45a5 -->

- **Pixel-light animations** (<!-- counts:pixel -->1<!-- /counts --> model). Per-pixel frames are uploaded to the
  light as a multi-packet stream. Home Assistant has no concept that fits, and
  a `light` entity is the wrong shape for it.
- **Electronic control** (<!-- counts:electronic_control -->12<!-- /counts --> models). These commands drive motorised
  accessories — barndoors, softbox arms, a pitch axis — not the light. They
  belong to a `cover`/`fan` entity for the accessory, which is a separate
  integration-shaped problem.
- **`modeType` 8** (<!-- counts:mode_8 -->34<!-- /counts --> models). The vendor app has no branch for it either —
  `getSceneModeTypeList` falls through — so those models get nothing from it in
  the Godox app. Nothing to implement until something is known about it.
- **Per-effect parameters beyond speed.** The V3 effects take further
  arguments (Lightning's trigger and twinkling, Flash's mode). They are sent as
  the vendor app sends them for an effect the user has not adjusted, from
  `FX_V3_DEFAULTS` and `FX_V3_EFFECT_DEFAULTS`. Exposing each
  would mean a number or select entity per parameter per effect — roughly forty
  extra entities on one light.
- **The colours of RGB Fade, RGB Flow and RGB Chase** (the TP and TPC lights).
  The three effects are offered, and sent as the app sends them before the
  user picks colours: its initial parameters and no colour blocks. The list of
  colour blocks the user edits in the app has no place in an effect list, so
  it cannot be chosen; the "Not in HA" column calls this *colour-block colours*.
- **Gel base and offsets.** The app's 3200 K / 5600 K gel base and its hue and
  saturation offsets are not exposed (always 0). Gel mode itself is part of
  the light entity's state: a brightness change or turn-on re-sends the gel.

### How much of this is trustworthy without a light

Both lights available while the colour half was written — an SL200III Bi and an
SL60II Bi — are bi-colour, `effectVersion` 0, no tint, no gels. So none of it
has been seen to work. The uncertainty is not uniform, though:

**Near-certain: the frames.** Every command here is built to the byte layout
read straight out of the vendor app's `GodoxCommandApi`, over the same CRC and
mesh path already proven on hardware, and each is asserted byte-for-byte in the
tests. Where this library sends the app's frame built from the app's own inputs
— HSI, the CCT-with-tint frame, the fan frame, the V3 effects at the app's
initial values — if the Godox app works, this works.

<!-- derives-from: GL-02 @385af753a1 -->
**The real risk is in the choices and the data, not the bytes.** Three places
where a perfectly well-formed frame could still be the wrong one:

1. **Channel rescaling is this repository's, not Godox's.** Home Assistant
   hands over 0-255 per channel; `rgbDisplay` 1 and 2 models take 0-1000 on the
   wire. `_async_send_channels` scales linearly between them. If Godox's own
   0-1000 is not linear in the same sense, the colour lands close but not
   exact. The frame is valid either way, so nothing would flag it.
2. **The gel number is confirmed in one image, not everywhere.**
   `build_color_chip_command` sends the catalogue's `sortNum`, as the app does,
   and the TP2R/TP4R/TP8R firmware indexes its gel table by exactly that number
   for the 8-byte `F8` form (GL-02). The `F4` and 10-byte `F8` forms, and other
   models' tables, have not been traced; a mismatch there would show the wrong
   gel, silently, since the integration does not decode the gel record.
3. **Which frame a model takes comes from the catalogue.** `rgbDisplay`,
   `effectVersion` and `colorChipVersion` decide the format; none of them is
   derivable from the protocol. A model mis-classified in Godox's own data, or
   mis-read here, gets a well-formed frame in a format it does not parse.

Community reports on a full-colour model would settle all three quickly. The
first thing to check is whether a mid-range colour looks right rather than
merely present -- that is what would catch (1).

## Readback support
<!-- derives-from: ST-08 @985732b5ab -->
<!-- derives-from: ST-09 @bd6bfb9617 -->
<!-- derives-from: RB-11 @f2ffe05ab7 -->
<!-- derives-from: RB-12 @b8b0a99040 -->
<!-- derives-from: RB-16 @678520a107 -->

**Verified on hardware** on the two lights tested — see
[live hardware records](../../live/README.md). On both, brightness readback
(commanded *and* panel-changed) works on stock firmware, as does commanded
colour temperature. Colour temperature changed on the light's own panel reaches
the record on the SL60II Bi but not on the SL200III Bi — and the BLE patch has
been **tested on hardware and does not deliver it**, because the MCU routes an
`0xFD` request and a panel change to the same frame builder. That ceiling is
the MCU's.

The BLE-firmware patch (65 bytes on each chip) is built and verified for all three chips
([flashing/README.md](../../firmware/flashing/README.md)), and flashing it is reliable — but it
has **no demonstrated benefit**, so nothing below should be read as a reason to
install it.

What each MCU does report, by family, is the state model's
[ST-08 and ST-09](../protocol.md#st-08-which-record-holds-which-mode-depends-on-the-family).
In short, from the firmware of the published images: C1 lights report their
current mode after every command (TP and TPC lights also after a panel change);
C2 and C8 lights report after every command and panel change, after their save
delay; the UL150Bi II (C3) sends only echoes; SL RF lights (C4) only an effect
echo; OP lights (C5), the EC7B (C6) and the LT1 (C7) nothing at all (RB-12).
In colour, gel and newer-frame effect modes the record is one the integration
does not decode (`A1`, `A2`, `A7`–`AA`), so nothing is read back there. A patch
cannot make a light report a panel change its MCU never sends.

Where an MCU image is not downloadable (most of the <!-- counts:mesh_products -->190<!-- /counts -->), what its MCU reports
is unknown; the two lights tested are covered by their live records.

## The two-element addressing fix (done)

Each of these lights occupies **two** unicast addresses — element 0 (the vendor
model and most SIG models) and element 1 (Light CTL Temperature). The allocator
strides by the element count, so a second light onto one network does not land
its primary address on the first light's element 1. (A per-node query for
a SIG model on element 1 must still target `node_address + 1` — relevant only if
the standard models are ever used, which they are not for control.)

## What this integration cannot reach
<!-- derives-from: ir/product-catalogue.json @413b396c4e -->

Godox's catalogue holds **<!-- counts:catalogue_products -->226<!-- /counts -->** products; **<!-- counts:mesh_products -->190<!-- /counts -->** are Bluetooth mesh and are in
scope. The remaining **<!-- counts:not_mesh -->36<!-- /counts --> are out of reach**, and the reason is not a different
radio. **<!-- counts:not_mesh_with_bt_firmware -->33<!-- /counts --> of the <!-- counts:not_mesh -->36<!-- /counts --> report `hasBtFirmware = true`** —
they *are* Bluetooth devices. They are simply not *mesh* devices, and Godox's
firmware API serves them none of the three mesh images. Querying every radioId at
once (necessary, because `supportRadioIds` is filtered to whatever you ask for)
gives exactly <!-- counts:mesh_products -->190<!-- /counts --> covered and <!-- counts:not_mesh -->36<!-- /counts --> not:

    LED6R, LED6Bi, G1200D, M400R, P2400R, MG800R, RGB01, F600Bi, AT200Bi,
    FR200Bi, FR150Bi, DL150D, DL200D, M1000R, MG4800R, MG4800D, AT20 Battery,
    AT20C Battery, LA300D II, LA200D II, LA150D II, LF30BI, FL200Bi 22K, LF20BI,
    FL100BI, MG6KR, HybridLite P02, LC500R II, LC500R Mini, FL600BI, FL400BI,
    ZB03, and a deprecated placeholder entry (004C, "FFFF弃用")
    (+ AD11, AD21, GF18M, which report no BT firmware at all)

### The app cannot reach them either

The `fff0`/`fff3` GATT channel in the Godox Light app looks at first like a
non-mesh transport — it carries the *same* command frames through the same
encoder. It is not one. It is a vendor side-channel on an already-provisioned,
already-mesh-logged-in connection, used only for pixel-light material upload and
MCU OTA. Three independent gates:

- `MeshGattUtils.enableNotifyRequest()` returns early unless
  `MeshLogin.isLogin()` — you cannot even subscribe without a mesh proxy login.
- `connectDeviceByMac()` looks the MAC up in the mesh database and refuses when
  the device is not provisioned.
- The GATT notify handler resolves MAC → mesh node and **drops** the payload
  when there is no match.

And the app has no concept of a non-mesh product: its only scan filters are the
mesh service UUIDs `0x1827`/`0x1828` plus the device name `GD_LED`, `0xFFF0` is
never matched in an advertisement, and no branch on `paVersion`,
`hasBtFirmware`, `lightType` or any radioId list ever selects GATT over mesh.

So this APK yields **no discovery signature, no handshake and no protocol** for
those <!-- counts:not_mesh -->36<!-- /counts -->. Supporting them would mean reverse-engineering an unknown protocol
from scratch, with no captured traffic. The plausible next step, untried, is
that the lights among them belong to a *different Godox app* — this catalogue
was fetched with `AppName: GodoxLight`.

## Summary

| | Stock firmware | With the BLE patch |
|---|---|---|
| **Control** (on/off, brightness, CCT, effects, fan) | all <!-- counts:lights -->186<!-- /counts --> light models, from the capability table | same |
| **Full colour** (HSI/RGBW/xy, gels, tint) | implemented for the models that list it | same |
| **Readback** (live brightness, commanded CCT) | depends on the MCU family; **works** on both lights tested | same |
| **Battery** (record `A6`) | read on the battery models; written by the MCU on every battery image read (ST-08) | same |
| **Readback** (CCT changed on the light's own dial) | model-dependent; correct on an SL60II Bi, not followed on an SL200III Bi | **no change** — tested |

The patch column is deliberately dull: flashing works, but the patch delivers
nothing readback-wise, because the remaining limit is in the MCU. The
integration reaches the whole Godox mesh range on stock firmware — control, full
colour, effects and gels, and readback where the light's MCU reports — with no
patch required.
