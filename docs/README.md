# How this was worked out

The research the integration is built on. Each layer holds one kind of
information and nothing else:

| Layer | What it holds | Where |
|---|---|---|
| **APK** | What the decompiled Godox Light app sends and reads, cited to source lines | [apk/](apk/README.md) |
| **Firmware** | What the firmware images are and what their code does, cited to addresses | [firmware/](firmware/bt-chip.md) |
| **Public API** | What Godox's public firmware and product API returns, and how to query it | [public-api/](public-api/firmware-api.md) |
| **Live** | What real lights did when tested, with raw frames — one record per light | [live/](live/README.md) |
| **Traceability** | How every frame, reply, conclusion, capability and option reaches the library and the integration, derived by a program; and the gaps | [traceability/](traceability/README.md) |
| **Consolidated** | Everything that combines layers: the protocol and how it behaves, polling, the per-model table, the app compared with this integration | [consolidated/](consolidated/protocol.md) |

An evidence layer never states another layer's conclusions; combining them is
the consolidated layer's job, and a live record wins over an analysis when they
disagree.

| | |
|---|---|
| [consolidated/protocol.md](consolidated/protocol.md) | The protocol: transport, framing, status requests, and its **Behaviour** — one conclusion per section, by ID. **Read first.** |
| [consolidated/commands.md](consolidated/commands.md) | Every frame, by command kind. **Generated** from `src/godox_mesh_bt/protocol_spec.json`. |
| [consolidated/polling.md](consolidated/polling.md) | How the integration reads a light: polling as a lossy probe. |
| [consolidated/models/models.md](consolidated/models/models.md) | Every model, with its value for each protocol selector. **Generated.** |
| [consolidated/standing.md](consolidated/standing.md) | Where each conclusion stands, model by model. **Generated.** |
| [consolidated/models/model-support.md](consolidated/models/model-support.md) | How model support is derived, and what cannot be reached. |
| [consolidated/vendor-app-vs-integration.md](consolidated/vendor-app-vs-integration.md) | What this integration does differently from the vendor app. |
| [firmware/bt-chip.md](firmware/bt-chip.md), [firmware/mcu/README.md](firmware/mcu/README.md), [firmware/images.md](firmware/images.md) | The Bluetooth chip, the MCU corpus, the images themselves. |
| [firmware/flashing/ota-login-gate.md](firmware/flashing/ota-login-gate.md), [firmware/flashing/](firmware/flashing/README.md) | OTA, and patching and flashing a Bluetooth image. |
| [live/sl60iibi.md](live/sl60iibi.md), [live/sl200iiibi.md](live/sl200iiibi.md) | The two lights tested. |

## Derivation

Anything written from something else says so, with a hidden marker holding a
hash of what it was written from:

```
<!-- derives-from: docs/firmware/bt-chip.md#41-fd-01-record-read-0x2fbe @3f9a1c02d4 -->   Markdown
# derives-from: RB-04 @77b2e01aa9                                                      code
```

Each conclusion also names, on a `**Frames:**` line, the spec frames whose code
must honour it; that line is metadata and is not hashed. The
[traceability](traceability/README.md) pages, generated from the call graph and
the markers, report any such frame with no marked point on its code chain.

A target is a conclusion ID, a file, a Markdown section, or a Python definition
(`path.py::Name`). When the upstream changes, `tests/test_markers.py` names every
spot derived from it; review each, then
`uv run python scripts/markers.py restamp <file>`. Tools that write files declare
`# produces:` and list their inputs as `derives-from` lines without a hash; a
regeneration test guards each. An input that exists only on the machine that ran
the tool — vendor material under the gitignored `nocommit/` — is declared
`# derives-from-local: <path>` instead: the graph records it, but the check does
not resolve it, so a clean checkout passes and still says what it could not
check. `uv run python scripts/markers.py graph` writes the whole graph to
[../ir/repo.json](../ir/repo.json).

A number the prose quotes about the model set — how many models have effects,
gels, a battery — is not typed by hand: it sits in a
`<!-- counts:NAME -->…<!-- /counts -->` fence, and
`scripts/generate_model_support.py` refills every fence from
`ir/models.json["counts"]` (which `scripts/build_ir.py` computes). The same test
that checks the generated pages fails when a fence is stale or names a count
that does not exist; to quote a new number, add it to `counts` in `build_ir.py`
first.

Where several sources are joined, one tool joins them into one intermediate
file, and everything downstream reads that file instead of the sources:

```
nocommit/api/, nocommit/firmware/      local-only vendor material
  │  scripts/refresh_catalogues.py, scripts/analyse_firmware.py
  ▼
ir/ product-catalogue, firmware-coverage, color-chips, firmware-measurements
  │  scripts/generate_capabilities.py  (+ docs/consolidated/models/model-notes.json)
  ▼
custom_components/godox_mesh/ir/capabilities.json, color_chips.json   ◄── read by Home Assistant
  │  scripts/build_ir.py  (+ firmware/mcu-families.json, consolidated/protocol.md Behaviour, live/ Results tables)
  ▼
ir/models.json
  │  scripts/generate_model_support.py
  ▼
consolidated/models/models.md, consolidated/standing.md

spec + call graph + markers + capabilities + options ── scripts/build_trace.py ──► ir/trace.json ── scripts/generate_traceability.py ──► traceability/

src/godox_mesh_bt/protocol_spec.json ── scripts/generate_protocol_tables.py ──► consolidated/commands.md
src/godox_mesh_bt/ ── scripts/vendor_lib.py ──► custom_components/godox_mesh/_lib/
```

## Applies to

Each conclusion's **Applies to** is the one authored field in the consolidated
layer: which models it covers. Comma-separated terms must all match; `|`
separates alternatives.

| Term | Matches a model whose… |
|---|---|
| `all` | every model |
| `bt` | any current Bluetooth image; `bt:LK8620` names one |
| `mcu:<family>` | MCU family in [firmware/mcu-families.json](firmware/mcu-families.json) |
| `effect:F3` / `effect:F7` | effect frame (`effect_version`) |
| `gel:<n>` | gel version (`color_chip_version`) |
| `model:<radioId>` | that one model — for a result that holds on the light tested and not on its siblings |
| `app` | none: a statement about the vendor app itself |

Scope a conclusion to what its evidence covers: a claim checked in one
Bluetooth image is `bt:LK8620` until the others are checked.

## Reproducing the inputs

Everything a tool produces is committed under [../ir/](../ir/), so everything
downstream rebuilds from a clean checkout. Hand-kept data sits beside the
document it comes from: [firmware/mcu-families.json](firmware/mcu-families.json)
(from the MCU audit) and
[consolidated/models/model-notes.json](consolidated/models/model-notes.json)
(per-model overrides, from the live records).

```bash
uv run python scripts/generate_capabilities.py
uv run python scripts/build_ir.py
uv run python scripts/generate_model_support.py
uv run python scripts/generate_protocol_tables.py
```

The rest — firmware images, the decompiled app, mesh keys — is vendor material
that is not redistributable, and lives only in the local, gitignored `nocommit/` directory (`api/`,
`apk/`, `firmware/`) that the tools below write to:

- **Catalogues.** `scripts/refresh_catalogues.py` fetches the product and
  firmware catalogues, handling the filtering trap in
  [public-api/firmware-api.md](public-api/firmware-api.md).
- **The Android app.** `Godox Light` 4.1.0, decompiled with jadx 1.5.1
  (`jadx -d nocommit/apk/jadx-out <apk>`); unpack resources separately for
  `resources.arsc`, which holds the effect names.
- **Firmware images.** `scripts/fetch_firmware.py`, from the URLs in
  `ir/firmware-coverage.json`; stock SHA-256s are in
  `ir/firmware-measurements.json`, patched ones in
  [firmware/flashing/](firmware/flashing/README.md).
- **Live records.** `uv run python -m godox_mesh_bt.research.live_probe --list`;
  see [live/README.md](live/README.md).

## What is deliberately absent

- **Godox firmware images, stock or patched.** Godox's copyrighted work; a
  patched image is a derivative of one. The repository ships the transformation
  (`tools/lk8620/`) and the checksums. The integration never downloads or
  flashes firmware.
- **The decompiled app.** Same reason. What it does is described in
  [apk/README.md](apk/README.md).
- **`mesh_state.json`.** Live network, application and device keys for a real
  mesh; gitignored. `mesh_state.example.json` shows the shape.
- **`tools/tc32/generate_sleigh.py`.** Third-party (trust1995/Ghidra_TELink_TC32);
  fetched, not vendored; gitignored.
- **Raw BLE captures** (`captures/`). They contain key material and device
  identifiers; gitignored.
- **A PyPI dependency on the library.** The integration carries its own copy in
  `custom_components/godox_mesh/_lib/`.

## Known gaps
<!-- derives-from: GL-01 @fc277b601c -->
<!-- derives-from: GL-02 @385af753a1 -->
<!-- derives-from: ST-08 @985732b5ab -->
<!-- derives-from: ST-09 @bd6bfb9617 -->
<!-- derives-from: ST-11 @1486b88e70 -->
<!-- derives-from: PW-05 @83da0ab41e -->
<!-- derives-from: PW-07 @285f8b8b60 -->
<!-- derives-from: ST-05 @a965c71b40 -->
<!-- derives-from: ST-06 @b1b1983eb9 -->
<!-- derives-from: ST-07 @531cf2b509 -->
<!-- derives-from: docs/consolidated/polling.md#switching-off-and-on @752bb67332 -->
<!-- derives-from: RB-08 @7594f0b884 -->
<!-- derives-from: docs/consolidated/polling.md#controls-used-while-the-light-is-off @fcbf147ded -->
<!-- derives-from: docs/consolidated/vendor-app-vs-integration.md#dimming-curve @6c2a3dfa30 -->
<!-- derives-from: docs/consolidated/vendor-app-vs-integration.md#effects @275372b098 -->
<!-- derives-from: docs/consolidated/vendor-app-vs-integration.md#gels @0652d50d9a -->
<!-- derives-from: docs/consolidated/vendor-app-vs-integration.md#keeping-state @28379c45a5 -->
<!-- derives-from: src/godox_mesh_bt/controller.py::GodoxController._handle_response @728dedbff7 -->

- **`firmware-measurements.json` cannot be regenerated in CI**, because the
  images are not committed. Locally, `fetch_firmware.py` then
  `analyse_firmware.py` reproduces it, except `EC7B`, which the firmware API
  does not serve. CI checks the half joined from committed artifacts
  (`tests/test_firmware_measurements.py`) and that the fetcher lays images out
  at their measured paths (`tests/test_fetch_firmware.py`).
- **Nothing is type checked in CI.** `ty` is a dev dependency no workflow runs
  (the pre-commit hook does, and passes), and `custom_components/`, `tests_ha/`
  and `tools/` are excluded from it.
- **Long frames are sent segmented, untested on hardware.** An access message
  of more than 11 bytes (opcode and parameters) does not fit one network PDU:
  xy, selfie, control mode, both gel frames (`F8`), both wide RGB frames
  (`F9`), most `F7` effects and Config AppKey Add. The library segments them as
  the Mesh Profile does (one sequence number per segment), checked byte for
  byte against the specification's sample Message #6
  (`tests/test_segmentation.py`), where earlier versions sent one oversized
  PDU. No light has received a segmented frame from it yet, and it sends each
  segment once: it does not wait for the light's Segment Acknowledgment or
  resend a missing segment. The vendor app instead sends such frames whole when
  the connected node's firmware supports a larger bearer
  ([apk/README.md](apk/README.md#transport-summary)). Inbound segmented replies
  are still not reassembled (RB-08).
- **The proxy needs an ATT MTU of at least 33.** One network PDU in a proxy
  PDU is up to 30 bytes, and the library does no proxy-level segmentation; with
  a smaller MTU the write is only warned about, and inbound proxy PDUs split by
  the proxy are dropped.
- **Untested frames.** Colour (HSI/RGBW), tint and the newer `F7` effect frame
  have never run against hardware, and gels have only been sent to a light that
  ignores `F8` (GL-01). The frames are asserted byte for byte against the app;
  the risk is in three inferences: the 0–255 → 0–1000 channel rescale, the gel
  number being the catalogue's `sortNum` (confirmed in firmware for one family
  and one frame form, GL-02), and each model's frame choice coming from
  catalogue fields.
- **Readback depends on the MCU family, and stops outside colour-temperature
  mode.** Some families report every command and panel change, some only echo
  commands, some write nothing (ST-09). Records for colour, gel and `F7` effect
  modes (`A1`, `A2`, `A7`–`AA`) are not decoded, so with readback on nothing is
  read back in those modes; a record of 9–13 bytes comes back segmented and is
  never reassembled (RB-08), though its segments still count as the light being
  heard ([consolidated/polling.md](consolidated/polling.md#what-a-poll-can-see-by-family)).
  Readback is off by default for every model without a live record.
- **An SL RF light's dimming curve cannot be kept.** While the dimming-curve
  select is not set, every `F0` carries `FF`, which most lights ignore; SL RF
  lights reset to linear on it, as on 0, and so does the fan command's `FF`
  there. A chosen curve comes back with the next `F0`
  ([consolidated/protocol.md](consolidated/protocol.md#st-11-f0-byte-4-selects-a-dimming-curve-the-light-keeps-and-a-command-without-a-curve-choice-resets-it-to-linear),
  [vendor-app-vs-integration.md](consolidated/vendor-app-vs-integration.md#dimming-curve)).
- **Gels.** The gel's 3200 K / 5600 K base and hue and saturation offsets are
  not exposed (always 0). Gel mode is part of the light entity's state, but it
  is what Home Assistant last sent: no gel record is decoded, so a gel left at
  the light's own panel is not seen, and after a power cut a TP, TPC or SL RF
  light shows entry 0 of its gel table rather than the gel (ST-07).
- **Controls used while a light is off follow what is known of it.** The gel
  select and the register controls follow the light's MCU family after a
  power-command off (PW-05), and hold the change for the next turn-on where
  the family is unknown — most models; register writes then go out at once, as
  the app sends them. A held gel is gel mode with nothing sent, restored
  across a restart like any gel.
  After a 0 % off a gel is
  sent and the light shown on, whatever the family; for an unknown family that
  rests on the same assumption as the 0 % off itself
  ([consolidated/polling.md](consolidated/polling.md#controls-used-while-the-light-is-off)).
- **Off as 0 % rests on no evidence where the firmware is unknown.** The
  default off sends the current mode at 0 %. That brightness 0 is off and the
  next non-zero brightness restores the light was measured with `F0` and `F3`
  on an SL60II Bi and read from code in the published families, colour modes
  and the selfie register included (PW-07); on a model whose MCU firmware is
  neither published nor tested it is untested, and on the tested lights so is
  every frame but `F0` and `F3`.
- **Power-command state across a power cut is inferred.** With *How to switch
  off* set to the power command, a light switched off that way comes back on
  after a mains power cycle, since the flag is never saved (ST-05). Home
  Assistant shows it on again when it answers after being unavailable, which
  is how a power cut shows — but only where the model's firmware is known to
  boot on (`boots_on`, from the published families), and only with a reading
  on, since a light with none is never marked unavailable. Where the family is
  unknown — most models — it keeps showing it off. Any unavailability is taken
  for a cut, a light out of range or an unreachable gateway included, and the
  light is shown in the state Home Assistant last sent, which it may not have
  saved yet (ST-06)
  ([consolidated/polling.md](consolidated/polling.md#switching-off-and-on)).
- **Newer-frame effect parameters** beyond speed are sent at the app's initial
  values (`FX_V3_DEFAULTS`, `FX_V3_EFFECT_DEFAULTS`); none is an entity. RGB
  Fade, RGB Flow and RGB Chase go out with no colour blocks, as the app sends
  them before the user picks colours; the blocks cannot be chosen
  ([consolidated/vendor-app-vs-integration.md](consolidated/vendor-app-vs-integration.md#effects)).
- **No inbound replay check.** The library accepts a reply that decrypts under
  the current IV index and comes from the node asked — and, for a status
  record, answers the record asked (`GodoxController._handle_response`); it
  keeps no per-source SEQ, so a recorded reply replayed later is taken as
  current. The vendor app's Telink stack rejects one
  ([apk/mesh.md](apk/mesh.md#proxy-filter-beacons-and-replay)).
- **Pixel-light animations and accessory control** are not implemented; see
  [consolidated/models/model-support.md](consolidated/models/model-support.md).
