# App state (APK evidence)

This is part of the APK evidence layer: it records only what the decompiled app does; conclusions combining layers live in [../consolidated/](../consolidated/). Citations and abbreviations are explained in [README.md](README.md#scope-and-evidence-standard).

## The app's model of a light's state

The app keeps its own copy of every light's state and never reads that state
back from the light (see [What the app never reads or sends](commands.md#what-the-app-never-reads-or-sends)).
This section is that copy: what it holds, what each action writes and sends,
and what the app does on power, connect, scenes and groups.

### What the app stores

One ObjectBox `FixtureLightJson` row per light per project, keyed by
`(fixtureNodeId, projectId)` (BMH:914-919); a group has a row of its own
(`ui/fixture_manager/viewmodel/FixtureManagerViewModel.java:542-555`). Every
setter saves the whole row (FLJ:937-939 → BMH:1204-1208).

| Field | Holds | Default for a new light |
|---|---|---|
| `isSwitch` | power, as the app believes it | on (FLJ:687; BMH:347-350) |
| `modeType` | the mode **screen last shown** | 1, CCT (FLJ:162) |
| `commandModeType` | the mode **last sent** | 1 (FCVM:1778-1782) |
| `intensityJson` | **one brightness for every mode**: whole percent plus a tenths digit | 50.0 % (`MF/Brightness.java:8-9`; FLJ:688) |
| `cctJson` | K÷100, tint, dimming curve | 5600 K, 0, 0 (`MF/CctModel.java:8-10`) |
| `hsiJson` | hue, saturation | 0, 0 (`MF/HSIModel.java:12-13`) |
| `rgbJson` | R, G, B, W, WW, A, C, L, type, `rgbDisPlay` | every channel 128 (`MF/RgbModel.java:8-17`) |
| `colorChipJson` | gel brand, number (`sortNum`), hue and saturation offsets, base, sort order, quick slots | brand "", 0, 0, 0, 3200 K (`MF/ColorChipJson.java:24-34, 76-97`) |
| `xyJson` | x, y ×10000, colour space | 3127, 3290 (`MF/XyModel.java:8-10`) |
| `cctSelfieJson` | selfie CCT | 5600 K (`MF/CctSelfieModel.java:8`) |
| `oldLightJson` | `effectVersion` 0: **one symbol and speed for all effects** | 1, 0 (`MF/OldLightModel.java:8-9`) |
| `newEffectSymbol` + 20 `FX*Json` | `effectVersion` 1: the chosen effect, and **each effect's own parameters** | effect 0; class defaults, e.g. speed 50 (`MF/FXFlashJson.java`) |
| `electronicControlJson` | motorised accessory state | zeros (`MF/ElectronicControlJson.java:16-21`) |
| `fanMode` | fan code last chosen | −1, never set (FLJ:162) |

No per-mode class has a brightness field, and every mode frame is built from
the one `intensityJson` (FCVM:1544, passed to every `CEA.on*Order` at
FCVM:1548-1776). Brightness can be stored and sent as **0**: the brightness
slider (`widget2/IntensitySlideControlView.java`) has no minimum setting (its
attributes are background colour, line weight, maximum, name, step, layout
style and progress colour, `com/godox/ble/mesh/R.java:15471-15477`), the
underlying `CustomSeekBar` clamps to `0..max` and maps the left end to 0
(`com/godox/common/view/CustomSeekBar.java:135`, `:244-245`), the typed-value
dialog offers `0`–max and accepts any value up to the maximum
(`IntensitySlideControlView.java:161`, `:180-181`), and the control screen
stores and sends whatever it reports (SCF:589-600). **Brightness is shared by all modes; every other parameter is
kept per mode**, and for the newer effects per effect. Defaults are the same
for every model (FLJ:684-723).

### How stored state becomes a frame

`startOrderEvent(mode)` (FCVM:1531-1784) is the only path in the current UI
from the row to a light frame:

1. Nothing is sent unless the light is not a demo node and `isSwitch` is true
   (FCVM:1535-1539). Mode 17 (accessory) is sent regardless.
2. **One frame** goes out, for the requested mode, carrying the shared
   brightness and that mode's stored parameters: CCT → `F0`; HSI → `F1` with
   mode byte 0; RGB → `F2`/`F9` by `rgbDisplay`; gel → `F4`/`F8` by
   `colorChipVersion`; xy → `FA`; effect → `F3` (`effectVersion` 0) or one `F7`
   for `newEffectSymbol` with that effect's parameters; selfie →
   `FC 08 05 …` with whole-percent brightness; accessory → `FC 07 …` /
   `FC 02 05 …` (FCVM:1548-1776). Pixel modes 1000–1002 send nothing here.
3. `commandModeType` is updated (FCVM:1778-1782).

Screen edits are queued at 240 ms (FCVM:138-156, 1479-1501); the frame is built
from the row when the entry is sent.

### What each action writes and sends

| Action | Writes | Sends |
|---|---|---|
| Edit a parameter in a mode screen | that mode's state | one frame for that screen's mode, if on (`MODE/CctModeFragment.java:508-510`, `HsiModeFragment.java:592`, `RgbModeFragment.java:581`, `ColorChipsModeFragment.java:640`, `XyModeFragment.java:336-337`, `FxModeFragment.java:745-757`) |
| Brightness on the control screen | `intensityJson` | one frame for the **shown tab's** mode (SCF:586-603) |
| **Switch mode tab** | `modeType` only | **nothing** (SCF:551-569 → FCVM:934-947) |
| Brightness in the device list | `intensityJson` | one frame for the stored `modeType`, the last tab **viewed** (FNLF:653-673, 1605-1615) |
| Pick a dimming curve on the CCT screen (`dimmingCurveMode` 1) | `cctJson.circleMode` | a CCT frame, if on (`MODE/CctModeFragment.java:474-477`, `:508-511`) |
| Pick a dimming curve in More settings (`dimmingCurveMode` 2; no model in the bundled catalogue) | `cctJson.circleMode` | an immediate `F0`, whatever mode the light is in (FNMF:465) |
| Pick a fan mode | `fanMode` | `F5`, not gated on power (FNMF:526-545) |
| Control mode, frequency, smoothness | nothing | `FC 03` writes (FNMF:550-571) |
| "All" brightness slider in the device list | every light row's `intensityJson`, and the project's total brightness | **nothing** (see below) |
| Pick an older-frame effect | `oldLightJson.symbol`; speed reset to 0 past its gears | `F3` (`MODE/FxOldModeFragment.java:373-381`) |

So a light changes mode on the **first edit in the new screen**, brightness
included, and that one frame carries the new mode's stored parameters and the
shared brightness. Opening a screen can also save without sending: the CCT
screen clamps its stored values to the model's range
(`MODE/CctModeFragment.java:373-386`), the RGB screen resets every channel to
centre when the stored `rgbDisPlay` differs (`MODE/RgbModeFragment.java:182-192`),
and the effect screen replaces a stored effect the model lacks with its first
(`MODE/FxModeFragment.java:251-257`).

**The "All" slider.** The device list's header row has its own brightness
slider. Its listener, `FixtureNodeTreeAdapter$mItemAllListener$1$onBind$1.onProgressChanged`,
does not decompile normally; its fallback listing (`FB
com.godox.ble.mesh.ui.home.adapter.FixtureNodeTreeAdapter$mItemAllListener$1$onBind$1`,
with `--no-inline-anonymous`, method at `:23-85`) agrees with jadx's
`--show-bad-code` output. On a user drag it sets every light row's
`intensityJson` from the position (tenths × 10 for a whole-percent light,
`:36-52`), sets the header's own row (`:64`), calls
`onSeekIntensityOrder(header, isTouchEnd)` (`:75`), and at the end of the touch
queues the light rows for a database save (`:77-83`;
`onAsyncBatchSaveFixtureInfo`, FNLF:628-640). `onSeekIntensityOrder`
(FNLF:652-673) updates the project's total brightness at the end of a touch
(when the current project is initialised) and otherwise calls `sendFrameLightQueueOrder`, which returns at once unless
the item is a light with a model record (FNLF:1606-1608). The header item is
neither: it is built with category `ALL` (−1) and no `LightDeviceBean`
(MVM:230-240; `CategoryEnum.java:21`; `isLight`, FNTB:479-481). So the "All"
slider sends no frame; each light gets the new brightness with its next frame.

### Power

- **On** (control screen, list, diagram): the row is set on, **the stored mode
  frame is sent first**, then after 50 ms `FE 00` twice (FCVM-on:57-86;
  FCVM-out:52-73). The state frame reaches the light while it is still off.
- **Off:** `FE 01` twice, nothing else.
- **`FE` only, no state:** the "All" switch (`FE` to `0xFFFF`; FNLF:950-1009),
  the diagram's total switch
  (`ui/home/mainbase/BaseMainDiagramProjectFragment.java:2672-2690`),
  remote-help switches (POA:1140-1182), and the scene-preset switch step
  (SPVM:150-153). Switching a group sets each online member's `isSwitch`;
  only the group address gets a frame (SCF:1241-1265).
- **While the app believes a light is off**, edits are saved and not sent
  (FCVM:1539). The next power-on sends the latest. A light switched on at its
  own panel gets nothing until the app's power button is pressed twice.

### Connect, start-up and selection

No state is pushed or read on connect, login, project open, node selection or
a node coming online: `startOrderEvent`'s only callers are FCVM, FNMF:465 and
SPLF:487. Selecting a node registers reply callbacks only (FCVM:1131-1142). The
Generic OnOff value of the online sweep is compared only with −1 (offline) and
never becomes `isSwitch` (`com/godox/sdk/model/FDSNodeInfo.java:32-38`;
MVM:622). Opening More settings is the one exception: it reads the registers and
pushes the stored fan code (see [What opening More settings sends](commands.md#what-opening-more-settings-sends)).

### Scenes, materials and remote help

- **Scene preset** (`bean/upload/UploadFixture.java:15-69`): captures every
  mode's state, brightness, `modeType`, `newEffectSymbol` and `isSwitch` per
  light; not `commandModeType` or `fanMode`. A light last controlled through
  its group is captured from the group's row (FN:235-237). **Applying** writes
  all of it into each light's row (BCU:110-217), then sends each light one mode
  frame (if the preset has it on) and `FE` twice, about 100 ms apart, whether
  the light is online or not (SPVM:402-523; DQU:101-152). Fan and register
  settings are not sent.
- **Material** (`database/table/FixtureMaterial.java:19-30`): one mode's state
  plus brightness (not for mode 17). Applying writes them, sets `modeType`, and
  sends one frame if on (FCVM:1209-1412; FMLF:567-585). Effect materials are
  off by one: save and apply number effects 1–20 (FMVM:282-300;
  FCVM:1237-1358) while `newEffectSymbol` is 0–19
  (`FxSymbolType.java:16-35`), so a saved effect material holds the previous
  effect's parameters and applies the right effect with its unchanged stored
  parameters.
- **Remote help:** the helper phone sends state to the remote-help server
  instead of the mesh (FCVM:1551; OOA:512-525); the receiving phone stores it
  and sends one mode frame only if its own row says on (POA:615-973). Tab
  changes arrive as `modeType` only.

### Groups and several lights

A group's controls send the group's own mode frame to the group address, built
as for one light (FNLF:1605-1615). They offer only what every member supports:
the intersection of modes, ranges and effects; no gels if `colorChipVersion`
differs, no effects if `effectVersion` differs, no RGB if `rgbDisplay` differs;
whole-percent brightness if any member is whole-percent (CCU:46-130, 335-348).
Members' rows are not updated except `isSwitch` and a `sourceType = Group` mark
(set on a group edit; a direct edit sets `Node`), which makes the group's row
count as the light's state for scene capture (`ui/home/mainbase/BaseMainActivity.java:465-473`;
FN:235-237). Propagating brightness to members is kept but `@Deprecated`
(`ui/home/adapter/FixtureNodeTreeAdapter$mGroupItemListener$1.java:53-98`).

### What updates the stored state from the light

Only two things: the motorised accessory's angle readback, written into
`electronicControlJson` (FCVM:1196-1198, 1415-1428), and a pixel light's `DF`
switch report, which sets `isSwitch` on **every online non-pixel light in the
project** (MVM:1244-1298). Battery, versions and register reads update the
screen only. Nothing reads mode, brightness, colour temperature, colour or
effect state back, so the app shows what it last **stored**: an edit made
while off, or a tab change, is stored and not sent.

### Per model

The stored state is the same for every model; the model decides which screens
exist and which frame each mode uses (`MainViewModel.getSceneModeTypeList`,
MVM:981-1041; the codes and their conditions are under
[Catalogue code tables](commands.md#catalogue-code-tables)). The accessory tab
needs a non-empty `electricControl` as well as `modeType` 17 (MVM:1025-1027). A
code the method has no branch for, 8 among them, gets no screen. Brightness is
in tenths for `luminance` 1000, whole percent otherwise (FNTB:458-461).

These per-model fields, `electricControl` and `dimmingCurveMode` among them,
are the model's product record (`LightDeviceBean`), fetched from the product
API or, failing that, loaded from the copy bundled as `assets/product.json`;
the fields and their shapes are under
[Per-model option lists](commands.md#per-model-option-lists).

**A stored mode with no tab.** CL10 (`4, 8, 9`) and RF1 (none) do not list
CCT, yet a new light's row starts in CCT (`modeType` 1). Opening the light's
control screen corrects the row, as follows. `initSceneMode` looks for the
stored `modeType` among the tabs, falls back to position 0 when it is absent,
and calls `setCurrentItem(i, false)` right after `setAdapter` (SCF:1003-1040).
In the AndroidX ViewPager2 compiled into the app, `setAdapter` resets the
current item to 0 (`androidx/viewpager2/widget/ViewPager2.java:965-974`), so
`setCurrentItem(0, false)` returns without a callback
(`ViewPager2.java:999-1002`); a non-zero position dispatches
`onPageSelected` at once (`:1013`; `ScrollEventAdapter.java:208-217`). Either
way the callback also comes when the pager lays out its new pages:
`RecyclerView.setAdapter` removes the old views
(`androidx/recyclerview/widget/RecyclerView.java:6970-6975`, `:4902-4910`),
the next layout finds the child range changed and calls
`dispatchOnScrolled(0, 0)` (`RecyclerView.java:4100-4104`, `:4255-4257`), and
`ScrollEventAdapter.onScrolled`, while idle, dispatches `onPageSelected` for
the laid-out position (`ScrollEventAdapter.java:308-316`). The tab layout
forwards it (`com/godox/common/kdtablayout/KDViewPagerHelper.java:24-25`,
`:102-106`; `KDTabLayout.java:599-606`, registered at SCF:545 before any node
is shown, SCF:1298), and the listener writes the tab's mode into the row with
`changeModeType` (SCF:547-567 → FCVM:934-947). So once the control screen has
shown the light, `modeType` holds the first listed mode. Until then, the
stored CCT `modeType` is what power-on (FCVM-on:59-67, FCVM-out:59-60) and the
list's brightness send: an `F0` at the stored brightness and colour
temperature (50 % and 5600 K for a new row).

## Open items

None: the questions this file listed are answered above.
