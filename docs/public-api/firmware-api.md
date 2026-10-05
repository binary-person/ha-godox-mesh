# Godox's firmware distribution API

This is the public-API evidence layer: what Godox's public HTTP firmware and
product API returns and how to query it; conclusions combining layers live in
[../consolidated/](../consolidated/).

> [!NOTE]
> Paths beginning `nocommit/` are a **local, gitignored directory, not part of
> this repository** — it holds Godox's firmware, their decompiled app and live mesh
> keys, none of which are redistributable. They are cited so each finding says
> where it came from. The publishable inputs are committed under
> [../../ir/](../../ir/), distilled by `scripts/refresh_catalogues.py`; see
> [README.md](../README.md#reproducing-the-inputs).

How the Godox Light app finds and downloads firmware, traced through the
Android APK and then verified against the live server. Written while looking
for a firmware image for the **SL200III Bi**.

**The headline result.** The API serves the SL200III Bi (`003F`) one `BTF`
image, `LK8620_MESH_GD_v000066`, which is a *generic Telink BLE-SoC image*
served to 114 products in the live catalogue (112 when the sweep is driven off
the APK's bundled `product.json`), not model-specific firmware. It returns **no
`MCUF` (main-MCU) entry** for the model. See
[What this does not get you](#what-this-does-not-get-you).

To be unambiguous, since the wording above has been misread once already: the
SL200III Bi **does** get firmware updates through the app, and this API is how
it finds them. What the API does not serve for it is a *main-MCU* image. See
[What the flags do and do not mean](#what-the-flags-do-and-do-not-mean).

Everything below is reproducible without an account. No login, no token.

## Source

| | |
|---|---|
| APK | `Godox+Light_4.1.0_APKPure.apk` (`nocommit/apk/`) |
| Version | 4.1.0, versionCode `2026071017`, flavor `online_google` |
| Decompiler | jadx 1.5.1 |
| Verified against live server | 2026-09-07 |

Paths below are relative to the jadx output root (`sources/`).

## The endpoint

`com/godox/ble/mesh/api/ApiService.java:164`:

```java
@POST("/godox/api/firmware/last/batch-list/GodoxLight")
Object getBatchFirmware(@Body List<GetBatchFirmwareBodyItem> list,
                        Continuation<? super BaseResponse<List<FirmwareInfo>>> continuation);
```

Base URL is `BuildConfig.HostName` = `https://www.godox.net/`
(`net/RetrofitManager.java:215`).

An older per-device form still exists at `ApiService.java:182`:

```java
@GET("/godox/api/firmware/{appName}/{category}/{paVersion}")
Object getFirmware2(@Path("appName") String, @Path("category") String,
                    @Path("paVersion") String, @Query("radioId") String, ...);
```

Its caller is marked `@Deprecated("不准确了，paVersion不止两个了")` — *"no longer
accurate, there are more than two paVersions"*. The server still routes it but
returns `{"code":400,"msg":"Data not found"}` for every combination tried. Treat
it as dead; use the batch endpoint.

## Authentication

There is none. `Authorization` is set unconditionally from
`Prefs.getString("token")` (`RetrofitManager.java:174`) and is an empty string
until you log in — the firmware endpoint does not look at it.

What the server *does* check is a three-header app gate. All three must be
present or you get `{"code":400,"msg":"Unauthorized APP, unsupported request"}`:

| Header | Checked? |
|---|---|
| `AppName` | **Yes.** Must be `GodoxLight` or `GodoxLight-Pad` (`constant/Key.java:69`). Arbitrary values rejected |
| `AppVersion` | Presence only. `1.0.0` is accepted |
| `SystemInfo` | Presence only. `x` is accepted |

Two headers instead of three is rejected, in every pairing. The app also sends
`MachineId` and `EquipmentName`, and appends `?lang=<tag>` via an interceptor
(`RetrofitManager.java:201`) — none of which are required. `Referer` is added
only for `file.godox.net` hosts, not for this one.

## Request

Body items are `{category, paVersion, radioId}`
(`bean/firmware/GetBatchFirmwareBodyItem.java`), built one or two per light in
`ui/firmware/vm/UpdateFirmwareViewModel.java:587`:

```java
if (lightBean.getHasBtFirmware())
    arrayList.add(new GetBatchFirmwareBodyItem("BTF", lightBean2.getPaVersion(), fdsNodeInfo.getType()));
if (lightBean.getHasMcuFirmware())
    arrayList.add(new GetBatchFirmwareBodyItem("MCUF", null, fdsNodeInfo.getType()));
```

- **`category`** — `"BTF"` = Telink BLE/mesh SoC, `"MCUF"` = main MCU.
- **`radioId`** — `fdsNodeInfo.getType()`, the 4-hex-digit model id.
- **`paVersion`** — BTF only; `null` for MCUF.

All three values come from `assets/product.json` in the APK, which is a cached
`BaseResponse` snapshot of `/godox/api/productV2/getProduct` (212 products).
For the SL200III family:

| radioId | productName | paVersion | hasBtFirmware | hasMcuFirmware |
|---|---|---|---|---|
| `003C` | SL200III | 0 | yes | no |
| `003D` | SL300III | 0 | yes | no |
| `003F` | **SL200IIIBi** | 0 | yes | no |
| `0040` | SL300IIIbi | 0 | yes | no |

So an SL200III Bi produces exactly one item, and no MCUF request at all.

The whole call, reduced to what the server actually needs:

```bash
curl -sS -X POST https://www.godox.net/godox/api/firmware/last/batch-list/GodoxLight \
  -H 'Content-Type: application/json' \
  -H 'AppName: GodoxLight' -H 'AppVersion: 4.1.0' -H 'SystemInfo: Android15' \
  -d '[{"category":"BTF","paVersion":0,"radioId":"003F"}]'
```

The batch is unordered and deduplicating: 264 items covering every product in
`product.json` collapse to 55 distinct firmware entries.

## Response

```json
{"code":200,"status":true,"msg":"Operation success","timestamp":1788754360765,
 "data":[{"appName":"GodoxLight","category":"BTF",
  "firmwareName":"LK8620_MESH_GD_v000066_20250403_beta.bin",
  "paVersion":0,"versionCode":102,"versionName":"000066",
  "downloadURL":"https://www.godox.net/godox/api/doc/download/1680457224855552",
  "versionPoint":"Known issues have been fixed(8620)",
  "created":"2026-07-02T05:38:59",
  "fileSizeBytes":148692,"fileSize":"145.21KB",
  "btf56versionEnable":false,"supportRadioIds":["003F"]}]}
```

Deserialised into `bean/FirmwareInfo.java`. The two categories return
*different shapes*, which is why the app matches them differently:

| Field | BTF | MCUF |
|---|---|---|
| `supportRadioIds` | list of models | absent |
| `radioId` | absent | scalar |
| `versionName` | set | `null` |
| `equipmentName` | absent | set |

Match rule, `UpdateFirmwareViewModel.java:619`: a BTF entry applies when
`firmwareInfo.paVersion == lightBean.paVersion` **and**
`supportRadioIds.contains(radioId)`; MCUF matches on the scalar `radioId`.

### Trap: `supportRadioIds` is filtered to your request

It is **not** the firmware's true support list. Ask for `003F` alone and you
get `["003F"]`; ask for `003C` and `003F` together and the *same* entry comes
back as `["003F","003C"]`. The list is filtered to whatever you asked for, so a
single-item response does not mean the image is model-specific.

To recover the real list, request every radioId at once. The result is only
**three** BTF images, keyed by `paVersion`, served to 190 of the 226 products
(114 + 62 + 14):

| paVersion | firmwareName | Version | Size | Models |
|---|---|---|---|---|
| 0 | `LK8620_MESH_GD_v000066_20250403_beta.bin` | `000066` | 145.21 KB | **114** |
| 1 | `LK8720_MESH_GD_v000066_20250403_beta.bin` | `000066` | 145.49 KB | 62 |
| 3 | `LK8728B_MESH_GD_v000067_20260603_beta.bin` | `000067` | 145.39 KB | 14 |

(Counts from the live product list. Driving the sweep off the APK's stale
`product.json` instead gives 112 / 60 / 14 — see [Do not trust the bundled
`product.json`](#do-not-trust-the-bundled-productjson--fetch-the-live-one).)

`paVersion` selects the **BLE module variant**, not the light. LK8620 / LK8720
/ LK8728B are the chip part numbers, and `versionPoint` for the first reads
"Known issues have been fixed(8620)". `paVersion` 2 exists in `product.json`
but returns nothing.

The 59 MCUF entries are genuinely per-product and are named accordingly
(`TP2R_TP4R_TP8R_V139`, `LA300R_200R_150R_V112`, `MG1200R_V111(1).bin`, …).
Exactly two SL/UL-series products have MCU firmware — SL300 RF (`00B5`) and
SL200 RF (`00B6`). Neither is an SL200III Bi; see [SL200 RF is a different
light](#sl200-rf-is-a-different-light).

Both responses are kept so the difference is checkable:
`nocommit/api/sl200iiibi-btf.json` is the single-item request for `003F`, and
`nocommit/api/firmware-batch-list-all.json` the full 264-item sweep. The same
firmware entry appears in each with a different `supportRadioIds`.

## Download

`downloadURL` is absolute and goes to an opaque doc-id endpoint on
`www.godox.net` — not a guessable path, and not `file.godox.net` where the
app's product images live. It is fetched verbatim, with no rewriting, through
`ApiService.java:151`:

```java
@Streaming
@GET
Object downloadFile(@Url String str, Continuation<? super ResponseBody> continuation);
```

reached via `UpdateFirmwareViewModel.downloadFirmwareFile` (`:504`) →
`BaseViewModel.downloadFile` (`:37`) → `ktx/DownloadKtxKt.downloadFile` (`:15`).
Files land in `context.getCacheDir()/download`. When `firmwareName` is absent
the app synthesises `file_base_ble_<versionCode>_<created>` (`:213`).

```bash
curl -sSL https://www.godox.net/godox/api/doc/download/1680457224855552 \
  -o LK8620_MESH_GD_v000066_20250403_beta.bin
```

Serves `application/octet-stream`, `content-disposition:
attachment;filename=1680457224855552.bin`, 148,692 bytes — matching
`fileSizeBytes` exactly. No app-gate headers needed on this one. The file
fetched on 2026-09-07 had sha256
`aa56783357eae820be9af03e61d5bea3f816bc0f6e7ea52333411cdd5d7afb0c`.

## What the flags do and do not mean

Read the two flags narrowly. They describe **what the app will OTA**, nothing
more:

| Flag | Means | Does not mean |
|---|---|---|
| `hasBtFirmware: true` | the app looks up and OTAs the Telink BLE/mesh image | — |
| `hasMcuFirmware: false` | the app never requests an MCU image for this model | *not* that the model has no MCU, and *not* that its MCU firmware is never updated |

An SL200III Bi (`003F`) is `hasBtFirmware: true`, so it **does** receive
firmware updates through the app — that is the `LK8620_MESH_GD_v000066` image
above. Nothing here says otherwise. So is the SL200Bi (`00D1`), on the same
image.

The counterexample for the second flag is in this repo. The UL150Bi II is
flagged the same way:

```
001D  UL150IIBI  hasBtFirmware=True  hasMcuFirmware=False
```

and yet Godox publishes a main-MCU image for it, `UL150Bi II V1.02.bin`, on its
web portal (see [Godox's other firmware channels](#godoxs-other-firmware-channels);
local copy `nocommit/firmware/1729857629339846.zip`, alongside a release-notes PDF).

## What this does not get you

For the SL200III Bi this API serves only a `BTF` image, the generic
`LK8620_MESH_GD_v000066` shared across its `paVersion` 0 products, and no
`MCUF` image.

### The MCU catalogue was queried directly, not inferred

The app's `hasMcuFirmware` flag is not evidence about what the server holds, so
`MCUF` was requested explicitly: for `003F` alone, with `paVersion: 0`, with
`paVersion: null`, and in a sweep of the entire radioId byte space
(`0000`–`00FF`, 256 items in one batch). All empty for `003F`. The control
(`002A`, TP2R) returned a result in the same requests, so the query form was
correct.

### Do not trust the bundled `product.json` — fetch the live one

The APK's `assets/product.json` is a **stale snapshot**: 212 products, against
**226** from the live `/godox/api/productV2/getProduct`. Fetch the live one:

```bash
curl -sS 'https://www.godox.net/godox/api/productV2/getProduct?lang=en-US' \
  -H 'AppName: GodoxLight' -H 'AppVersion: 4.1.0' -H 'SystemInfo: Android15'
```

Two things only the live data shows.

**Seven products gain `hasMcuFirmware: true`** — MA5R Plus (`00A9`), SL300 RF
(`00B5`), SL200 RF (`00B6`), MS15R (`00C4`), ParTrix S (`00C8`), LT1 (`00CF`),
AD00-02 (`EC7B`). The catalogue-driven sweep below returns an `MCUF` entry for
each of the 59 products whose live `hasMcuFirmware` is true, these seven
included; a stale snapshot can show them out of step.

**radioIds are not one byte.** The live set includes `00DA`–`00DF`, `EC77`–
`EC7F`, and `10000`. A sweep of `0000`–`00FF` is therefore *not* exhaustive;
drive sweeps from the live product list instead.

### Per-model fields of the product API
<!-- derives-from: ir/product-catalogue.json @413b396c4e -->

The live response uses 40 field names: each of the 218 lights carries 39 (all
but `type`), and each of the 8 accessory entries (`category` 1–4) 13. The committed snapshot, [ir/product-catalogue.json](../../ir/product-catalogue.json),
keeps all of them except `id`, `productImage`, `remarks` (empty on every
product) and `created`/`createdBy`/`updated`/`updateBy` (timestamps and staff
names), and from each `electricControl` entry drops `productImage`, `iconUrl`
and `id`. The option lists `controlMode`, `frequency` and `smoothness` keep only
`code` and `nameEn` of their nine localised names. The fields below were added
to the snapshot after its first cut. Counts are over the 226 live products
(fetched 2026-09-12); "absent" means the 8 accessories do not send the field.

| Field | Returns | What the app does with it |
|---|---|---|
| `category` | int: 0 on the 218 lights; 1–4 on the accessories (1 ×1, 2 ×5, 3 ×1, 4 ×1) | stored per model (`database/table/LightDeviceBean.java:32`); not described in the APK layer |
| `type` | int, sent only by the 8 accessories: 0 ×6, 1 ×2 | not a field of `LightDeviceBean`; not described |
| `dimmingCurveMode` | int: 0 ×132, 1 ×86, absent ×8; no product has 2 | the dimming-curve gate: [apk/commands.md](../apk/commands.md#v2-frames-8-bytes) |
| `dimmingCurve` | bool: true ×86, exactly the products with `dimmingCurveMode` 1 | not a field of `LightDeviceBean`; not described |
| `electricControl` | list of `{radioId, productName, category, type, productImage, iconUrl, id}`, naming catalogue accessories; non-empty on 13 lights: ZB03 + GF18M ×9, AD21 ×2, AD11 ×2 | needed for the accessory screen: [apk/state.md](../apk/state.md#per-model) |
| `accessorySupport` | bool: true ×13, exactly the lights with a non-empty `electricControl` (and `modeType` 17) | not a field of `LightDeviceBean`; not described |
| `fanGear` | string: `"1"` ×136, `"2"` ×2, `"3"` ×6, `"4"` ×74 | not a field of `LightDeviceBean`; not described |
| `gmVersion` | int: 0 ×127 (exactly the products whose `greenMagenta` is 0–0), 1 ×27, 2 ×64 | not a field of `LightDeviceBean`; not described |
| `powerType` | string, all 226: `"0"` ×13, `"1"` ×60, `"2"` ×153 | not a field of `LightDeviceBean`; not described |
| `powerShow` | bool, all 226: true ×16 | not a field of `LightDeviceBean`; not described |
| `batteryReturnType` | int, all 226: 0 ×45, 1 ×5, 2 ×2, 4 ×174 | not a field of `LightDeviceBean`; not described |
| `knowledActive` | int: 1 on all 218 lights | not a field of `LightDeviceBean`; not described |
| `hasMcuFirmware` | bool, all 226: true ×59 | [What the flags do and do not mean](#what-the-flags-do-and-do-not-mean) |

"Not a field of `LightDeviceBean`" means only that the app's per-model record
(`LightDeviceBean.java:30-59`) has no field of that name; whether the app reads
the value elsewhere is not established.

### The definitive sweep

Both categories, all 226 live radioIds, 452 body items, one request, on
2026-09-07 (`nocommit/api/firmware-sweep-live-products.json`):

| | Count |
|---|---|
| BTF images | **3** (`paVersion` 0 / 1 / 3, as tabled above) |
| MCUF entries | **59**, one for each product whose live `hasMcuFirmware` is true, AD00-02 (`EC7B`) included |
| SL/UL-series products with MCU firmware | **2** — SL300 RF (`00B5`), SL200 RF (`00B6`) |

The `MCUF` sweep of `0000`–`00FF` made earlier the same day
(`nocommit/api/firmware-mcuf-sweep-all-radioids.json`, [above](#the-mcu-catalogue-was-queried-directly-not-inferred))
also returns 59 entries, but not the same 59: it has `00C9`
(`TimoLink BT V105.bin`, equipment "TimoLink BT"), a radioId that is not in the
product catalogue, and it cannot reach `EC7B`, which is not a one-byte
radioId. Taken together, the API serves `MCUF` images for 60 radioIds.

**How the committed snapshot is produced.** `scripts/refresh_catalogues.py`
does not repeat the single 452-item request. Its fetch step asks for `BTF`
with every live radioId under every `paVersion` the catalogue uses, in one
request (`firmware_sweep.json`), and for `MCUF` with every live radioId and
`paVersion` null, in a second (`mcu_sweep.json`). When those files are absent,
its distil step reads `firmware-sweep-live-products.json` for the `BTF`
entries, and for the `MCUF` entries the union of
`firmware-mcuf-sweep-all-radioids.json` and the `MCUF` entries of
`firmware-sweep-live-products.json`; the committed
[ir/firmware-coverage.json](../../ir/firmware-coverage.json) was distilled that
way, so its `mcu` list holds all 60 (`00C9` and `EC7B` included).

For `003F` (SL200III Bi): **BTF yes** (`LK8620_MESH_GD_v000066`), **MCUF
none**. Also none for `003C`, `00D1`, or `001D`.

That last one still matters: the UL150Bi II's MCU firmware demonstrably exists
— it is in `nocommit/firmware/1729857629339846.zip`, and Godox publishes it on the web
(see [Godox's other firmware channels](#godoxs-other-firmware-channels)) — yet
the API does not serve it. **The API's MCU catalogue is incomplete relative to
what Godox actually ships**, so a negative result here is not evidence that
firmware does not exist, only that this API will not hand it over.

### Things that do not work

Recorded so nobody spends the requests again. All return `200` with
`items: 0`, or are ignored:

| Attempt | Result |
|---|---|
| Empty body `[]` | 0 items |
| `category` without `radioId` | 0 items |
| `radioId` as `"*"`, `""`, or `null` | 0 items |
| `category` of `""`, `APP`, `PA`, `BTF56`, `MCU` | 0 items — only `BTF`/`MCUF` are real |
| `MCUF` with `paVersion` 0 or `null` for `003F` | 0 items |
| `appName` path segment (`Godox`, `KNOWLED`, `G3`, `GodoxPhoto`, …) | **ignored** — every value returns the identical result |

There is no unfiltered listing: both fields must match exactly.

### SL200 RF is a different light

The API serves `SL200RF_V113.bin` as an `MCUF` entry for radioId `00B6`, not
`003F`. The two products also differ in BLE SoC as the API and product data
report it (`paVersion` 1 / LK8720 for `00B6`, 0 / LK8620 for `003F`) and in
product line — SL200 RF is an RF-equipped variant. It is not the SL200III Bi's
entry.

## Godox's other firmware channels

The `godox.net` app API is not Godox's only firmware distribution. There is a
separate, entirely unrelated **web portal on `godox.com`**, and it is where the
UL150Bi II image in this repo came from:

```
https://www.godox.com/firmware-continuous-light/
  → /static/upload/other/20241025/1729857629339846.zip     # UL150Bi II V1.02
```

That is byte-for-byte the file at `nocommit/firmware/1729857629339846.zip`. So the two
channels carry **different** firmware: godox.com publishes main-MCU `.bin`
images for continuous lights; the app API publishes Telink BT images plus a
partly-overlapping MCU set.

### What the portal actually holds

Eight firmware categories exist, all `/firmware-<category>/`:
`launcher-installers`, `flash`, `continuous-light`, `audio`, `monitor`,
`control-system`, `Cameras-Printers`, `Intercom-Systems`.

Continuous Light is 3 pages, **15 files total**, and contains **no SL-series
firmware at all**: UP-C150, UL150Bi II, UL150II, SZ150R, LD75R, LD150R,
LD150RS, LE200Bi, LE300Bi, LE600Bi, LA600Bi, LA600R, LA300Bi,
LA300R/LA200R/LA150R, FL-D200.

Two link conventions: legacy
`/static/upload/other/{YYYYMMDD}/{numeric-id}.{zip,rar}` and current
`/Downloads/{Brand}_Firmware_{MODEL}_{VERSION}.zip`. The `/Downloads/`
directory returns **403** (no listing), and since the version string is part of
the filename it is not guessable — do not try.

Note the portal can be *behind* the API: LA300R/LA200R/LA150R is `V1.11` on the
web and `LA300R_200R_150R_V112` on the API.

### Channels ruled out

| Source | Result |
|---|---|
| SLIII product page (`/product-d/SLIII.html`) | has a **"Product Firmware"** heading with **nothing under it** — the category exists and is empty for this family |
| G3 Firmware Launcher V2.0 (macOS build inspected) | manifest `Config/G3_firmware_20241219.json`, live copy at `/Downloads/G3_firmwares.json` — 69 entries, all FLASH / Control_System / AUDIO. **No continuous lights whatsoever**. The 45 MB installer was deleted after this check; the live manifest URL is enough to re-confirm it |
| `godox.cn` | does not resolve (NXDOMAIN) |
| `knowled.com` | no continuous-light firmware section |
| Resellers (MoLight, Strobepro) | Strobepro mirrors SZ150R, LD75R, LD150R, LD150RS, F200Bi, F400Bi, F600Bi, M600Bi — **no SL III**. MoLight only links back to Godox |

The G3 manifest is worth knowing about regardless: it is a plain published JSON
listing every flash/trigger firmware with `device_id`, `version`,
`release_date`, changelog text, and a `firmware_url` relative to
`base_url: /Downloads/G3_V2.0_bins`.

### Conclusion on obtaining SL200III Bi MCU firmware

Five independent published sources — the app API, the godox.com portal, the
SLIII product page, the G3 manifest, and two reseller mirrors — and none holds
a main-MCU image for `003F`. The one remaining route is a support request to
Godox for the specific model. (The UL150Bi II image came from the godox.com
portal, [above](#godoxs-other-firmware-channels), not from a support request.)

### The whole SL line, for reference
<!-- derives-from: ir/product-catalogue.json @413b396c4e -->
<!-- derives-from: ir/firmware-coverage.json @2eb2ee1151 -->

All 20 SL-series products in the live catalogue, compiled by hand from
`nocommit/api/product_live.json` and
`nocommit/api/firmware-sweep-live-products.json` (both 2026-09-07; the same
data is committed as [ir/product-catalogue.json](../../ir/product-catalogue.json)
and [ir/firmware-coverage.json](../../ir/firmware-coverage.json)):

| radioId | Product | paVer | BT image | MCU firmware |
|---|---|---|---|---|
| `000E` | SL100D | 0 | LK8620 | — |
| `000F` | SL100Bi | 0 | LK8620 | — |
| `0034` | SL300II | 0 | LK8620 | — |
| `0035` | SL300IIBi | 0 | LK8620 | — |
| `0039` | SL60IID | 0 | LK8620 | — |
| `003A` | SL60IIBi | 0 | LK8620 | — |
| `003B` | SL150III | 0 | LK8620 | — |
| `003C` | SL200III | 0 | LK8620 | — |
| `003D` | SL300III | 0 | LK8620 | — |
| `003E` | SL150IIIbi | 0 | LK8620 | — |
| `003F` | **SL200IIIBi** | 0 | LK8620 | — |
| `0040` | SL300IIIbi | 0 | LK8620 | — |
| `005C` | SL150R | 0 | LK8620 | — |
| `005D` | SL300R | 0 | LK8620 | — |
| `00A3` | SL300R | 0 | LK8620 | — |
| `00B5` | SL300 RF | 1 | LK8720 | **`SL300RF_V113.bin`** |
| `00B6` | SL200 RF | 1 | LK8720 | **`SL200RF_V113.bin`** |
| `00B7` | SL150 RF | 1 | LK8720 | — |
| `00D0` | SL300Bi | 0 | LK8620 | — |
| `00D1` | SL200Bi | 0 | LK8620 | — |

Three things this settles:

- **Bi vs daylight is irrelevant to firmware distribution.** Every pair shares
  one BT image and neither member has MCU firmware.
- **MCU availability tracks nothing systematic** — not generation, not
  `paVersion`, not even RF family: SL150 RF sits alongside SL200/SL300 RF on
  LK8720 and gets none. It is simply whichever models Godox shipped a fix for.
- **There is no SL200II.** Second-gen SL appears only as SL300II, SL300IIBi,
  SL60IID and SL60IIBi. Absence from this catalogue means "not a BLE-mesh
  product known to this app", not "does not exist".

"Bi" is not a reliable capability signal in the product data: `SL200Bi`
(`00D1`) reports 1800–10000 K, a full-colour range.

### Boundary note

Two avenues were deliberately **not** taken, because they mean fishing for
unpublished records rather than reading published ones:

- enumerating the opaque numeric IDs behind `/godox/api/doc/download/{id}`;
- probing the `/api.php/cms/...` CMS routes on godox.com for unlisted content.

Everything documented here came from public pages, a published JSON manifest, a
freely downloadable installer, and the app's own documented API with
well-formed queries.

### MCU images that pair with the SL200III Bi's own BT firmware

Products with the same `paVersion` as `003F` (0) are served the same
`LK8620_MESH_GD_v000066` BTF image. There are **16** such products with a
downloadable MCUF entry in the catalogue-driven sweep:

TP2R, TP4R, TP8R, TPC2R, TPC4R, TPC8R, MG1200R, LP400Bi, LP600Bi, LP1200Bi,
LP400R, LP600R, LP1200R, ML100R, ML80Bi, AD00-02.

The downloaded images, and a comparison of these candidates with the
SL200III Bi by catalogue fields, are in
[../firmware/inventory.md](../firmware/inventory.md).

## The colour-chip catalogue
<!-- derives-from: ir/color-chips.json @6f5e171fb2 -->

The gel list has an endpoint of its own on the same host, declared as
`getColorChipsV5` (`com/godox/ble/mesh/api/ApiService.java:173-174`):

```java
@POST("/godox/api/colorConfig/getColorV5")
Object getColorChipsV5(@Body RequestBody requestBody, Continuation<? super BaseResponse<List<ColorChipBean>>> continuation);
```

No call site of `getColorChipsV5` appears in the jadx output; the app's
bundled copy, `assets/colorchips.json`, is loaded by
`CommonConfigLoadApi.initColorDataInsertDb`
(`com/godox/ble/mesh/CommonConfigLoadApi.java:30-54`).

`scripts/refresh_catalogues.py` posts an empty JSON object (`{}`) with the
three app-gate headers and no token, and the server returns the whole list.
The response fetched on 2026-09-12 (`nocommit/api/colorchips.json`) is a
`BaseResponse` whose `data` holds **1,344** entries, each with `id`,
`colorNum`, `hexString`, `colorName`, `colorChipVersion`, `brandSeries`,
`referenceType`, `sortNum`, `created`, `updated` and `r`/`g`/`b`. The
committed [ir/color-chips.json](../../ir/color-chips.json) keeps
`colorChipVersion`, `brandSeries`, `referenceType`, `colorNum`, `colorName`,
`sortNum` and `hexString`.

| `colorChipVersion` | `brandSeries` | `referenceType` | Entries | Distinct `sortNum` |
|---|---|---|---|---|
| 0 | `L-GEL` | — | 40 | 20: 0–19 |
| 0 | `R-GEL` | — | 40 | 20: 0–19 |
| 1 | `L-GEL` | — | 390 | 195: 0–195 without 141 |
| 1 | `R-GEL` | — | 238 | 119: 0–118 |
| 2 and 3, each | `L-GEL` | `COLOR.` / `700` / `COR.` / `COS.` / `600` | 89 / 41 / 39 / 18 / 9 | the same counts, each from 0 |
| 2 and 3, each | `R-GEL` | `CINE.` / `CAL.` / `COR.` / `SPC.` | 46 / 33 / 33 / 10 | the same counts, each from 0 |

Every version-0 and version-1 entry appears twice, identical except for `id`;
the version-2 and version-3 lists have no duplicates, and version 3 repeats
version 2's per-sub-brand counts. `sortNum` counts from 0 within a version,
brand and (from version 2) `referenceType`.

## Reusable facts

- `radioId` is the stable model key across both `product.json` and the firmware
  API. `003F` = SL200III Bi.
- `product.json` in the APK is a full offline product database: colour-temp
  ranges, effect lists and gears, fan gears, battery types, `paVersion`, and
  the `hasBtFirmware`/`hasMcuFirmware` flags — 212 products, all without a
  network call. Refreshed at runtime from
  `/godox/api/productV2/getProduct`.
- Everything served here is a `_beta` build.
