# The vendor app and this integration

Where this integration does something differently from the Godox Light app.
Each row combines the app evidence ([../apk/README.md](../apk/README.md))
with this repository's code, and carries markers on both, so a change to either
side fails the checks until the row is reviewed.

## Reading state
<!-- derives-from: ST-10 @abe45607fc -->
<!-- derives-from: docs/apk/commands.md#what-the-app-never-reads-or-sends @857b8ea0ba -->
<!-- derives-from: custom_components/godox_mesh/mesh.py::GodoxMeshLink.async_probe_status @c8f628f9e3 -->
<!-- derives-from: custom_components/godox_mesh/mesh.py::GodoxMeshLink._on_status @2882c011e2 -->

The app never requests a mode record: its only `FD 01` asks for battery (`A6`),
and it keeps its own copy of each light's state instead (ST-10). This
integration probes record `03` for every light with readback on, and uses a
reply only when it answers a recent probe and no command overlaps it
([polling.md](polling.md)).

## Acknowledgement
<!-- derives-from: docs/apk/commands.md#what-the-app-never-reads-or-sends @857b8ea0ba -->
<!-- derives-from: docs/traceability/gaps.md#builders-and-parsers-no-controller-method-calls-3 @7685a654ba -->

Neither sends `E0`. The library can build the frame (`build_status_ack`) for
research; no controller method calls it (the trace's
[gaps](../traceability/gaps.md#builders-and-parsers-no-controller-method-calls-3)).

## Segmented replies
<!-- derives-from: RB-08 @7594f0b884 -->
<!-- derives-from: src/godox_mesh_bt/controller.py::GodoxController._handle_response @728dedbff7 -->
<!-- derives-from: custom_components/godox_mesh/mesh.py::GodoxMeshLink._on_heard @f6d52dc684 -->

A record of 9–13 bytes (`A7`–`AA`) comes back segmented, and an unacknowledged
segmented reply is resent for about five seconds (RB-08). The library neither
acknowledges nor reassembles segmented messages (`live_probe` reassembles
them for research), so such a record is never decoded. Its segments still
count as the light being heard, so a light whose current record is one of
these stays available.

## Versions
<!-- derives-from: VR-01 @9eb521c451 -->
<!-- derives-from: VR-02 @5250beb4f3 -->
<!-- derives-from: docs/apk/commands.md#af-20-bt-version-and-pa-value @c9dec5a2b7 -->
<!-- derives-from: docs/apk/commands.md#af-30-product-and-mcu-version @fa0aacba45 -->
<!-- derives-from: src/godox_mesh_bt/protocol.py::parse_version_response @2634078516 -->
<!-- derives-from: src/godox_mesh_bt/protocol.py::parse_mcu_version_response @13c56ab4fe -->
<!-- derives-from: src/godox_mesh_bt/protocol.py::McuVersion.is_unset @bb68ec7c32 -->
<!-- derives-from: custom_components/godox_mesh/light.py::GodoxLight._async_read_versions @a250690be3 -->

The app asks for both versions in its firmware-update flow; this integration
reads both for every light at start-up and shows them on the device, each on
its own, so an unanswered read shows `not answered` without hiding the other;
until both are answered they are read again whenever the light comes back from
unavailable. The
Bluetooth version is byte `[4]` in both, which the integration shows in hex
(`0x66`); the app also reads byte `[5]` as its PA value (VR-01), which the
library ignores. The MCU block is parsed as the app does (`a + b/100` and
`c`), but where the app uses only `a + b/100`, the device page shows both, and
shows `not reported` for a block that holds no version (VR-02).

## Battery
<!-- derives-from: ST-08 @985732b5ab -->
<!-- derives-from: docs/apk/commands.md#a6-battery @9765c63d98 -->
<!-- derives-from: custom_components/godox_mesh/const.py::DEFAULT_BATTERY_INTERVAL @2b590cc539 -->
<!-- derives-from: custom_components/godox_mesh/sensor.py::GodoxBatterySensor @baafa15312 -->

The app sweeps every 180 s, 240 ms between lights. This integration reads the
battery of every battery-powered light every 60 s by default, set per light,
as its own reading, on by default and separate from state readback. The battery
lights whose firmware has been read write their battery record themselves
(ST-08), so it does not depend on the family's state reporting; a changing
charge has not yet been seen on a real battery light.

## Power
<!-- derives-from: ST-10 @abe45607fc -->
<!-- derives-from: docs/apk/state.md#power @55ee619574 -->
<!-- derives-from: custom_components/godox_mesh/light.py::GodoxLight.async_turn_on @0453863353 -->
<!-- derives-from: custom_components/godox_mesh/light.py::GodoxLight.async_turn_off @ac1a4d2588 -->
<!-- derives-from: custom_components/godox_mesh/light.py::GodoxLight._availability_changed @df7601e136 -->
<!-- derives-from: ST-05 @a965c71b40 -->

The app sends `FE` twice, and on power-on sends the stored mode frame 50 ms
before it (ST-10). This integration switches off by 0 % brightness by default,
or sends `FE` once when set to use the power command; turning on sends `FE 00`
first, where it sends one at all, then the colour, gel or effect frame 0.1 s
later.

Neither can see a power cut. The app keeps showing a light it switched off with
`FE 01` off after the light comes back on by itself (the flag is never saved,
ST-05). The integration shows such a light on again when it answers after
being unavailable, where the model's firmware is known to boot on, and only
with a reading on ([polling.md](polling.md#switching-off-and-on)).

## Keeping state
<!-- derives-from: ST-01 @3b35c3299b -->
<!-- derives-from: ST-04 @c486a9f28f -->
<!-- derives-from: docs/apk/state.md#what-the-app-stores @9f011f98da -->
<!-- derives-from: docs/apk/state.md#what-each-action-writes-and-sends @d8bdb9cc67 -->
<!-- derives-from: custom_components/godox_mesh/light.py::GodoxLight.async_turn_on @0453863353 -->
<!-- derives-from: custom_components/godox_mesh/select.py::GodoxColorChipSelect.async_select_option @6bce60615d -->
<!-- derives-from: custom_components/godox_mesh/models.py::while_off_action @c7d6c6806b -->
<!-- derives-from: custom_components/godox_mesh/models.py::GodoxRuntimeData.async_write_register @d0d6bbfaee -->
<!-- derives-from: custom_components/godox_mesh/light.py::GodoxLight._async_gel_changed @779fd72244 -->
<!-- derives-from: PW-05 @83da0ab41e -->
<!-- derives-from: PW-06 @4d2bf55cdd -->
<!-- derives-from: PW-07 @285f8b8b60 -->
<!-- derives-from: ST-10 @abe45607fc -->

Both keep one brightness per light, which matches the lights (ST-01). The app
also keeps every mode's parameters and, on power-on or a brightness change,
re-sends the mode last shown. The integration keeps one current mode: the
light entity re-sends the gel in gel mode, the running effect, or otherwise its
colour temperature or colour, on every turn-on and brightness change, and sends
that mode at 0 % to switch off. Gel mode is set by the gel select and left by
any colour, colour temperature or effect the light entity sends (ST-04), and
the select then shows *None* — a choice of its own, as the effect list's
*Off* is. The app keeps each mode's parameters while another is shown, so
returning to its gel screen re-sends the gel last picked; in the integration,
the gel has to be picked again.

While the app believes a light is off, it stores mode edits and sends nothing
until the next power-on; the control-mode, frequency and smoothness writes it
sends regardless (ST-10). The integration holds back tint, CIE xy, effect gear,
the selfie range and the dimming curve until the light is on. For the gel select
and the register controls (control mode, frequency, smoothness, accessory
recognition) it follows the light where it knows what the light will do, and
the app where it does not
([polling.md](polling.md#controls-used-while-the-light-is-off)):

- **Off as 0 %** (the default, which the app does not have): the light is on at
  brightness 0, whatever its family. A gel goes out at the brightness a turn-on
  would restore, which lights it (PW-07), and the light entity shows on; a
  register write leaves it dark, and is sent.
- **Off as `FE 01`, family known:** sent. The light entity shows on where the
  family turns on at that frame (C1 and C4 at a gel, C4 at a register write)
  and stays off where it stores it or does not act on it (C2, C5, C8's gel,
  C1's registers). On the UL150Bi II (C3) a frame that lights it leaves it off
  inside, so the next `FE 01` is ignored (PW-06); such a frame would be held,
  though neither control sends one it acts on.
- **Off as `FE 01`, family unknown** (most models): as the app. A gel is held
  — the light entity is in gel mode, nothing is sent — and the next turn-on
  sends it in place of the colour frame; a register write is sent at once, as
  the app sends device settings whatever it believes. On a light that turns on
  at a register write (C4 does), that lights it unseen, as it does with the
  app.

Gel mode, held or not, is restored across a restart of Home Assistant from the
gel select's state, and the next turn-on sends the gel.

Tint and the dimming curve differ from the app in one way. The app shows them
only on its colour-temperature screen, and any edit there sends a
colour-temperature frame, which ends a running effect. The integration shows
them as controls of their own, so changing one while an effect runs stores it
for the next colour-temperature frame and leaves the effect running.

## Effects
<!-- derives-from: FX-01 @6d4159c3ef -->
<!-- derives-from: docs/apk/commands.md#v2-frames-8-bytes @ca2f509936 -->
<!-- derives-from: docs/apk/commands.md#f7-parameters-per-sub-type @37a0598748 -->
<!-- derives-from: src/godox_mesh_bt/protocol.py::build_effect_command @78950f82d8 -->
<!-- derives-from: src/godox_mesh_bt/protocol.py::FX_V3_DEFAULTS @91c888c96b -->
<!-- derives-from: src/godox_mesh_bt/protocol.py::FX_V3_EFFECT_DEFAULTS @4b067e84c5 -->
<!-- derives-from: custom_components/godox_mesh/capabilities.py::_has_v3_frame @c9d2ccb1d5 -->
<!-- derives-from: src/godox_mesh_bt/protocol.py::build_fx_color_block_command @724c13e5b3 -->
<!-- derives-from: custom_components/godox_mesh/capabilities.py::GodoxEffect.speed_max @d866b3a0c3 -->

- **The older frame's byte 6.** The app's `F3` carries the brightness tenths in
  byte 6; the library sends `FF` there and a whole percent in byte 1.
- **Newer-frame parameters.** Each `F7` effect has its own parameters
  (Lightning's trigger and twinkling, Flash's mode, …). The integration exposes
  only the speed, as the effect-gear number, and sends every other parameter as
  the app sends it for an effect the user has not adjusted, so the frame is the
  app's byte for byte. Until a gear is set, the number shows unknown and the
  effect goes out at the app's initial speed (50; Firework 10). Lightning,
  Police Car, SOS and Music have no speed, and the gear number does not apply
  to them.
- **Colour-block effects.** RGB Fade, RGB Flow and RGB Chase (on the TP and TPC
  lights) are built from a list of colour blocks the user edits in the app.
  Home Assistant offers all three in the effect list and sends each as the app
  sends it before the user has picked any colours: the app's initial speed,
  direction, colour length and, for Fade, background colour, and no colour
  blocks — the header alone. The speed follows the effect-gear number like any
  other newer-frame effect's; the colour blocks cannot be chosen.

## Gels
<!-- derives-from: GL-02 @385af753a1 -->
<!-- derives-from: docs/apk/commands.md#v3-frames-variable-length @13871f656d -->
<!-- derives-from: src/godox_mesh_bt/protocol.py::build_color_chip_command @c4b5ba9538 -->

Both send the gel's `sortNum` (GL-02). The app also lets the user pick a
3200 K or 5600 K base (gel versions 2 and up) and hue and saturation offsets
(version 3 and up); the integration exposes neither and sends 0 in those
fields.

## Dimming curve
<!-- derives-from: ST-11 @1486b88e70 -->
<!-- derives-from: docs/apk/state.md#what-each-action-writes-and-sends @d8bdb9cc67 -->
<!-- derives-from: src/godox_mesh_bt/protocol.py::build_cct_command @1a3cdadda5 -->
<!-- derives-from: src/godox_mesh_bt/protocol.py::build_fan_command @9cb6c2dc49 -->
<!-- derives-from: docs/apk/commands.md#v2-frames-8-bytes @ca2f509936 -->
<!-- derives-from: custom_components/godox_mesh/select.py::GodoxDimmingCurveSelect @ef7f3ca07b -->
<!-- derives-from: custom_components/godox_mesh/light.py::GodoxLight._dimming_curve @71e8a79183 -->

The app sends the stored curve choice in every `F0`, 0 (linear) until the user
picks one on the colour-temperature screen, so until then it turns a TP or TPC
light, which defaults to exponential, to linear (ST-11). The integration offers
the same choice, as a dimming-curve select on the same models
(`dimmingCurveMode` 1), with the app's four curves in the app's order and a
fifth option, *Light's own curve*, which it starts in and which can be picked again at any time. While it is chosen every `F0`
carries `FF`, which most lights ignore, keeping their own curve; the SL RF
lights reset to linear on it, as on 0, and no value keeps their curve. Once a
curve is chosen every `F0` carries it, and the choice re-sends the
colour-temperature frame at once when the light is on in colour-temperature
mode with no effect running. On models without the choice the integration
sends 0, as the app does, and the library's own default stays the app's 0. The
fan command, the app's and the integration's alike, carries `FF` where SL RF
lights read the curve, which resets it to linear there; the integration's next
`F0` sets a chosen curve again.

## Frames received
<!-- derives-from: docs/apk/commands.md#every-reply-the-app-parses @a5e335a1d8 -->
<!-- derives-from: src/godox_mesh_bt/protocol.py::parse_v2_payload @8b06737529 -->

The app never checks a received CRC; the library rejects a status record whose
CRC is wrong, and does not check battery or version replies. The app parses `AC` register answers and `DF` reports; the library
handles neither.

## Reliable requests
<!-- derives-from: docs/apk/README.md#transport-summary @b1f2e3b187 -->
<!-- derives-from: docs/apk/commands.md#single-slot-callbacks @541b8795a1 -->
<!-- derives-from: src/godox_mesh_bt/controller.py::GodoxController._handle_response @728dedbff7 -->

The app resends a request that expects an answer until one arrives, and
matches a battery or version reply to its request by nothing but its first
bytes. This integration never waits on a poll (it probes), and sends version
and battery requests once, with a timeout; the library takes a reply only from
the node asked, and a status record only for the record asked.

## Proxy filter and what reaches the phone
<!-- derives-from: docs/apk/mesh.md#proxy-filter-beacons-and-replay @f7dd662085 -->
<!-- derives-from: docs/firmware/bt-chip.md#6-the-uart-link @9dc8a9036c -->
<!-- derives-from: src/godox_mesh_bt/controller.py::GodoxController.connect @53b7de4e27 -->
<!-- derives-from: src/godox_mesh_bt/controller.py::GodoxController._handle_response @728dedbff7 -->

Both set the same proxy filter: a whitelist of the client's own address and
`FFFF`. Under the Mesh proxy rules that admits replies (sent to the requester)
and publications to `FFFF`, and nothing sent to a group — except that the
Bluetooth chip adds `0xFEF0`, the group its `DF` reports go to, to its own
proxy filter whenever the client adds an address. So `DF` reports reach both
clients through the light they are connected to. The app acts on them only for
pixel lights; nothing in the library or the integration uses `DF`.

The app's Telink stack drops a network PDU whose SEQ does not exceed the last
one from that source; the library does no such check and accepts any reply
that decrypts and matches the node (and, for a status record, the record)
asked.
