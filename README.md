# Godox Bluetooth Mesh — Home Assistant integration

Control Godox Bluetooth Mesh lights from Home Assistant, installable through
HACS.

## What you get

One `light` entity per light, with brightness and colour temperature over that
model's own range — a 1800–10000 K light gets its full span, and a fixed-daylight
model gets no colour slider at all. Lights are discovered automatically over
Bluetooth, and can be provisioned onto a mesh network from inside Home Assistant
— no phone app, no command line.

Several lights on one mesh network share a single Bluetooth connection, so ten
lights cost one connection slot rather than ten.

## Supported hardware

**<!-- counts:lights -->186<!-- /counts --> Godox Bluetooth Mesh lights**, across all three of Godox's mesh radios
(LK8620, LK8720, LK8728B). They all speak one identical vendor protocol, so
support is not per-model code — the integration ships a capability table and
reads the light's own model ID during pairing.

| | |
|---|---|
| On/off, brightness | all <!-- counts:lights -->186<!-- /counts --> |
| Effects | <!-- counts:effects -->177<!-- /counts --> models |
| Colour temperature, per-model range | <!-- counts:cct_range -->159<!-- /counts --> bi-colour models |
| No colour-temperature control | <!-- counts:no_cct_range -->27<!-- /counts --> models: <!-- counts:fixed_5600 -->25<!-- /counts --> fixed 5600 K, plus the CL10 (colour only) and the LT1 (pixel modes only) |
| Battery level | <!-- counts:battery -->25<!-- /counts --> battery-capable models, on by default |

Families include SL, ML, P, M, LA, F, MG, LE, LC, LP, WT, DL, TL, UL, LDX, RS,
OP and others. Godox's mesh range is <!-- counts:mesh_products -->190<!-- /counts --> products in total; the other <!-- counts:mesh_accessories -->4<!-- /counts --> are
motorised accessories (the AD00-01/AD00-02 soft-light modifiers, AD88 and
LF100MPY) that report no colour temperature and are not exposed as lights.

**Find your model:** [docs/consolidated/models/models.md](docs/consolidated/models/models.md) is a generated,
one-row-per-model list — what each light gets, how confident that support is,
and anything the vendor app can do that this integration cannot. Regenerate it
with `uv run python scripts/generate_model_support.py`.

**Is your model verified?** Only a handful are confirmed on real hardware so far
— [docs/consolidated/models/models.md](docs/consolidated/models/models.md) marks which, with any known quirks. The rest
are catalogue-derived: the integration sends the vendor app's own frames, but
the specific light has not been exercised here. If yours works — or misbehaves —
please post it on the [model support
board](https://github.com/binary-person/ha-godox-mesh/issues/1); confirmed
models and quirks are curated into `docs/consolidated/models/model-notes.json`.

**Not supported:** <!-- counts:not_mesh -->36<!-- /counts --> Godox products that are *not* mesh
(<!-- counts:not_mesh_with_bt_firmware -->33<!-- /counts --> of them report Bluetooth firmware) —
including the FL100BI/200Bi/400BI/600BI, LF20BI/LF30BI, LA150D/200D/300D II,
LC500R II and Mini, MG4800R/D, and AT20 Battery. Godox's own app cannot reach
them over mesh either. See
[docs/consolidated/models/model-support.md](docs/consolidated/models/model-support.md) for the full list and the
evidence.

## Requirements

- Home Assistant **2026.6.0** or newer — the first release shipping `bleak` 3.x,
  which this integration requires.
- A Bluetooth adapter or an ESPHome Bluetooth proxy within range of the light.
  The connection must be *connectable*; a listen-only proxy is not enough.

Nothing is installed from PyPI — the library ships inside the integration.

## Install

1. In HACS, open the **⋮** menu (top right) → **Custom repositories**.
2. Add `https://github.com/binary-person/ha-godox-mesh` with type
   **Integration**, then search for *Godox Bluetooth Mesh* and download it.
3. Restart Home Assistant.
4. The light is usually discovered automatically. Otherwise go to
   **Settings → Devices & services → Add integration → Godox Bluetooth Mesh**.

## Setup

The config flow offers up to three paths to get the keys: provision this light,
add it to a Godox mesh you already set up here (shown once there is one), or
paste existing keys. Then you confirm which model the light is (pre-selected
when the light advertises it), which sets its controls, and choose how it is
switched off and how its state is read. Each path's first screen, and the one
shown if it fails, has *Back to the setup choices* to pick another; a failure
also offers *Try again*. If the light took the new network key but not its
application key, the keys are kept while the dialog is open, so trying again
only redoes the binding and needs no factory reset. Provisioning shows its
progress, each stage (the network keys, then the application key) giving up
after 45 s; a light Home Assistant hears advertising but not in pairing mode
is reported as such at once.

### Provision this light

For a light in pairing mode. How you get there varies by model — usually
holding the Bluetooth button until the light flashes — but whatever steps you
would follow to pair it with the Godox app are the right ones here. Home
Assistant then generates a fresh network key and application key, runs the
Bluetooth Mesh provisioning exchange, and binds the key to the light's vendor
model.

This replaces any pairing with the Godox app; the app will not see the light
again until you reset it and re-add it there.

### Use existing mesh keys

For a light already provisioned elsewhere, for example by the bundled
`godox-mesh provision` CLI. Paste the contents of its `mesh_state.json`:

```json
{
  "network_key": "<32 hex characters>",
  "app_key": "<32 hex characters>",
  "device_key": "<32 hex characters>",
  "provisioner_address": 1,
  "node_address": 2,
  "iv_index": 0,
  "sequence_number": 300000
}
```

Only `network_key` and `app_key` are required; everything else falls back to
the values shown, except that there is then no device key. On import the sequence number is raised to at least 300000 —
see [Troubleshooting](#the-light-ignores-commands).

## Several lights

Two shapes work, and the choice is a trade of Bluetooth connection slots
against convenience.

### One network, many lights

After adding the first light, use **Configure** on the integration:

- **Provision a new light onto this network** — factory reset the light, pick
  it from the list. It joins using the keys this entry already holds, is
  assigned the next free unicast address, and has the application key bound.
- **Configure a light** — set a light's model and its settings (switching off
  and on, reading its state and battery, colour controls; see
  [Settings per light](#what-can-be-read-back-and-what-cannot)), correcting a
  wrong model pick without removing and re-adding it.
- **Reprovision a factory-reset light** — puts a light that was factory reset
  back onto this network at its old address, so it keeps its name, settings
  and entities.
- **Remove a light** — removes its entity and device. The last light cannot be
  removed; delete the integration entry instead.

A factory-reset light can also be added to an existing mesh straight from the
**Add device** button. All lights on one entry share a single Bluetooth
connection; this is the slot-efficient shape.

### One entry per light

Add the integration once per light, provisioning each with its own keys. Every
light gets its own direct connection, so nothing is shared and no light can
affect another — but it costs one connection slot each.

### Which to choose

An ESP32 Bluetooth proxy has **three** connection slots by default, five if you
raise `bluetooth_proxy: connection_slots` and `esp32_ble: max_connections`
together. Use separate entries while you are inside that budget, and one network
once you are not — for example when a scene switches on more lights at once
than you have slots.

## Which light Home Assistant connects to

A Bluetooth Mesh network is entered through any one node: Home Assistant opens
an ordinary connection to a single light, and that light relays to the rest of
the mesh. If the light an entry was created against is unplugged, the connection
moves to another node, so the rest of the mesh stays reachable.

A node is recognised as belonging to this network two ways. By **known
address**: the BLE address of each light provisioned onto the mesh is recorded,
so a reachable one can be used directly — including right after a reconnect,
when it advertises Node Identity rather than the Network ID. And by **Network
ID**: proxy-capable nodes advertise the network's Network ID, so any light on
the network is recognised, even one this install never provisioned.

From those, the node to connect through is the head of a short list:

- A reachable node is a candidate unless it has failed to connect more recently
  than it last advertised. A failed connection takes a node off the list; its
  own next advertisement — proof it is back — puts it on again.
- The node already in use is kept, so the connection does not churn as signal
  drifts (each reconnect costs a beacon echo and two filter messages).
  Otherwise the list is ordered freshly-heard nodes first — ahead of ones only
  lingering in Home Assistant's device cache after going quiet — then by signal
  strength. Which node it is does not matter, so the configured light gets no
  special weight; it is only the fallback when nothing is reachable.
- Each node gets one connection attempt before the next is tried, so a light
  that advertises but will not connect is passed over for a sibling within one
  command rather than retried on the same dead address.
- A node that drops its connection soon after opening is ranked below steadier
  ones, and the connection is handed to a sibling instead of reopened on the
  flaky node. This is a ranking penalty only — a node that is the sole one
  reachable is still used.

If nothing of this network is reachable, selection falls back to the configured
address, so behaviour is never worse than a fixed gateway. The connection is
held for five minutes of idle time, then released so the adapter's slot is free.

## What the entity does

Each light is one `light` entity with the colour modes its model has (colour
temperature, hue and saturation, direct channels or CIE xy), its gels and the
lighting effects the firmware supports. Values are restored across
restarts.

**Controls follow the model.** At pairing, the config flow asks which model the
light is (a searchable list, pre-selected when the light advertises its model)
and gives it the right controls from there, and its name: the model's, with the
last four digits of its address (*SL200IIIBi (FB7E)*). The flow waits up to 15 s
for an advertisement that carries the model; a light that advertises neither a
model nor a name is called *Godox light (FB7E)* until one is picked. Controls: the
correct colour-temperature range — 2800–6500 K, 1800–10000 K, and so on — or, for
a fixed-daylight light, brightness only with no colour slider. This comes from a
per-model capability table, so a new Godox mesh light is a new table row, not new
code. If you leave the model unset, the light still works on a standard
2800–6500 K colour-temperature control.

<!-- derives-from: docs/consolidated/vendor-app-vs-integration.md#effects @275372b098 -->
<!-- derives-from: docs/consolidated/vendor-app-vs-integration.md#keeping-state @28379c45a5 -->
**Effects are named, and per-model.** An SL200III Bi offers Lightning, Candle
and Firework — the effects that model actually ships — rather than a numbered
list shared across the range. RGB Fade, RGB Flow and RGB Chase, which the TP
and TPC lights list, are offered too, sent as the Godox app sends them before
any colours are picked: their colour blocks cannot be chosen from an effect
list. Selecting an effect, a gel and setting a colour or colour temperature are
mutually exclusive in the protocol, so doing any one clears the others. A model the table does not know falls back to a small set named by
number.

<!-- derives-from: custom_components/godox_mesh/capabilities.py::GodoxEffect.speed_max @d866b3a0c3 -->
<!-- derives-from: FX-04 @bb4ef761d4 -->

**Effect gear** is a separate `number` entity, because Home Assistant's light
platform has no concept of it. Set it before picking an effect, or change it
while one is running — it re-sends the effect and takes hold at once. It appears
on all <!-- counts:effects -->177<!-- /counts --> models with effects. The <!-- counts:effects_f7 -->122<!-- /counts --> on the newer effect frame take a 0–100
speed on the effects that have one; Lightning, Police Car, SOS and Music take
none, and the slider does not apply to them. Until it is set, a newer-frame
model's number shows unknown and its effect starts at the vendor app's own
initial speed; an older-frame model's starts at gear 0. Each of the <!-- counts:effects_f3 -->55<!-- /counts --> on the older frame has at least one
effect with more than one gear. On the older frame the value is the effect's
gear index, not a slow-to-fast speed: the firmware decides what each gear looks
like, and the catalogue gives only a count, so the numbers carry no guaranteed
direction.

**On the older frame some effects ignore it**, and you can see which before choosing: the effect
list annotates the ones that have gears — *Lightning (2 gears)* — and leaves
the rest plain. On an SL200III Bi two of seven are annotated; on a TL60,
thirteen of fourteen.

Once an effect is running the slider re-bounds itself to that effect, so it
collapses to a single position on one that has one gear. Both the plain and
annotated names work in automations.

The same information is in the entity's attributes:

| attribute | |
|---|---|
| `applies_to_effects` | the effects on this light that respond to the slider |
| `gears_per_effect` | how many gears each of those accepts |

An SL200III Bi lists two (Flash Light and Lightning, two gears each); a TL60
lists thirteen, most with three. The value is clamped per effect, so asking for
gear 2 while running a one-gear effect sends 0 rather than being rejected.

The gear is deliberately *not* folded into the effect list. It would read well on
a light like the SL200III (7 effects becoming 9 entries), but <!-- counts:effects_f3_three_gear -->51<!-- /counts --> of the <!-- counts:effects_f3 -->55<!-- /counts -->
older-frame models have three-gear effects, which would turn a 14-entry dropdown
into 39 rows of near-duplicates.

**Fan speed** is a separate `select` entity, for the <!-- counts:fan -->73<!-- /counts --> models that expose
controllable speeds. Its first position is labelled *Silent* (the catalogue's
own name in every language but English, which says OFF); whether it stops the
fan on any model has not been tested.

### What can be read back, and what cannot
<!-- derives-from: ST-08 @985732b5ab -->
<!-- derives-from: ST-09 @bd6bfb9617 -->
<!-- derives-from: FX-05 @9cdb501975 -->
<!-- derives-from: RB-11 @f2ffe05ab7 -->
<!-- derives-from: RB-16 @678520a107 -->
<!-- derives-from: docs/consolidated/polling.md#what-a-poll-can-see-by-family @41bd4c4700 -->

This is the distinction that matters in daily use, because a light that cannot
report something will always show you what Home Assistant last sent it. What a
light reports at all depends on its MCU family: some report every command and
panel change, some only echo commands, and some report nothing
([what a poll can see, by family](docs/consolidated/polling.md#what-a-poll-can-see-by-family)).
Both lights tested report.

| | Polled | If your light misreports it |
|---|---|---|
| Brightness | yes, in colour-temperature mode, older-frame effects and, where the family reports it, gel mode; **can be switched off** | turn off *Include brightness* |
| Colour temperature | yes, in colour-temperature mode, **can be switched off** | turn off *Include colour temperature* |
| Colour (HSI, RGB, xy), gel | **no** — those records are not decoded | shows what was last set |
| Effect, effect gear | older effect frame only: confirmed on an SL60II Bi, expected on the other models with that frame | elsewhere shows the last effect and gear you selected |
| Fan speed | **no** | shows the last speed you selected |
| Battery | separately, see below | — |

Brightness is read back on both lights tested, panel changes included.

On the SL60II Bi, which uses the older `0xF3` effect frame, the running effect
and its gear are read from status record `A3`, for commands and panel changes
alike
([FX-05](docs/consolidated/protocol.md#fx-05-the-running-effect-its-gear-and-its-brightness-can-be-read-back));
other older-frame models are expected to do the same but are untested. Lights
on the newer `0xF7` frame keep their effect in record `A7`, which the
integration does not decode, so on those the effect and gear show what was last
set. The fan is not read back either. Entities that are not read back are
`assumed_state` and restore their last value across restarts.

Colour temperature is the one most likely to go wrong in a way you would
notice. On the SL60II Bi it follows changes made on the light's *own dial*. On
the SL200III Bi it does not: after a dial change the record keeps showing
5600 K (whether that is a stale value or a constant cannot be told), so the
slider in Home Assistant would jump to something that is not what the light is
doing, and that model's colour-temperature polling is off by default. Other
models are untested. Turning *Include colour temperature* off leaves brightness
polling untouched and keeps the colour slider on whatever was last commanded.

**Live state can be polled on stock firmware** — no patch, no flashing — on
lights whose MCU reports it. Turn on *Read the light's state* in the light's
settings and Home Assistant asks the light what it is actually doing instead of
showing what was last commanded. It is on by default only on the two models
verified on hardware, the SL60II Bi and the SL200III Bi; elsewhere turn it on
yourself:

- **Brightness** is live, including changes made on the light's own control
  panel. Verified on an SL200III Bi and an SL60II Bi; panel changes reach the
  records only on some MCU families.
- **Colour temperature** is live when it was set from Home Assistant. For a
  change made on the light's own *panel*, behaviour differs by model, as above.
  The integration shows what the light reports rather than guessing which is
  which. If your light reports a colour temperature that is not its real
  setting, turn off *Include colour temperature*.

With polling on, a light that stops answering — powered off, or out of range —
shows **unavailable** after a few missed polls, and comes back when it answers
again. A light with no reading on (neither state nor battery) has no such
signal, so it always shows its last commanded state and stays available.

With polling off, every entity is `assumed_state` and shows what was last
commanded. See [docs/live/README.md](docs/live/README.md)
for exactly what was measured, on which light.

<!-- derives-from: PW-07 @285f8b8b60 -->
<!-- derives-from: RB-10 @f671c98ed2 -->
<!-- derives-from: ST-05 @a965c71b40 -->
<!-- derives-from: docs/consolidated/polling.md#switching-off-and-on @752bb67332 -->
**Settings per light** are in three groups, under *Configure* → the light:

- **Switching off and on.** *How to switch off*: **0 % brightness** (default) —
  off sets the light to 0 %, and on returns it to the last brightness. On a
  light that reports its brightness, polling sees it go off and on, including
  from its own brightness control on the models that report a change made
  there. Or **Power command**, the light's own on/off as the Godox app uses,
  which no poll can see; on many models a light switched off this way comes
  back on after a power cut. Where the model's firmware is known to start up
  on, Home Assistant shows it on again when it answers after being
  unavailable — which needs a reading on (state or battery), since a light
  with none is never marked unavailable; elsewhere it keeps showing it off
  ([polling.md](docs/consolidated/polling.md#switching-off-and-on)). *Also send power-on when turning
  on from off* (default off) adds the power command to a turn-on, to bring back a
  light switched off by the power command elsewhere: the app, an earlier
  version of this integration, or the light's power button. After a power-on the
  integration waits 0.1 s before the next command.
- **Reading the light.** *Read the light's state* (polling), the poll
  interval (default every 10 s), and whether brightness and colour temperature
  are taken from it; and, on battery models, *Read the battery* (on by default,
  every 60 s).
- **Colour controls** (models that accept CIE xy): use x/y instead of hue and
  saturation.

How polling handles replies, commands in between and lights that stop answering
is in [docs/consolidated/polling.md](docs/consolidated/polling.md).

<!-- derives-from: custom_components/godox_mesh/light.py::GodoxLight._async_read_versions @a250690be3 -->
**Versions.** The device page shows the firmware versions each light reports,
for every light: `Bluetooth <version>, MCU <version>` — the Bluetooth version
in hex, `0x66` (LK8620, LK8720) or `0x67` (LK8728B) for the current stock
images — with the MCU part reading `not reported` when the light's MCU returns
no version, or `not answered` when a read got no reply. They are read at
start-up, and again each time a light that did not answer both comes back from
unavailable.

<!-- derives-from: custom_components/godox_mesh/sensor.py::GodoxBatterySensor @baafa15312 -->
<!-- derives-from: ST-08 @985732b5ab -->
**Battery** needs no patch either. Godox does not implement the standard
Bluetooth Mesh battery model — charge is carried over their vendor protocol, in
its own status record (`A6`), which answers on stock firmware. A sensor appears
for each battery-capable model and is read on its own interval (*Read the
battery*, on by default, and *Battery interval*), whether or not *Read the
light's state* is on. A missed reply keeps the last charge until the light is
unavailable, and the charge is restored across a restart; the sensor is listed
under the device's diagnostics. Mains-powered lights (most of the range,
including the SL200III Bi) have no battery and get no sensor.

> The battery record has only been read from *mains* lights, which answer a
> constant 100 %. The firmware of the battery models that could be examined
> writes the record itself; that a real battery light reports a *changing*
> percentage is expected but untested.

## Troubleshooting

### The light ignores commands

Every mesh command consumes a sequence number, and a node silently drops any
message at or below the highest it has already seen — its replay protection
list. No error is reported; commands simply do nothing.

It means the stored counter is behind the light's — most often after importing
mesh state (**Use existing mesh keys**) whose `sequence_number` is lower than
what the light has already accepted.

The integration keeps its counter ahead of use and persists it before sending,
so in normal operation it recovers on its own. If a light stays unresponsive,
re-import its mesh state with a higher `sequence_number`, or re-provision it.

### The light will not connect

These lights accept **one connection at a time**. If Home Assistant times out
connecting to a light that is clearly powered on and in range, something else
is holding the session:

- The Godox phone app. Close it fully, and disable Bluetooth on the phone or
  move it out of range — it reconnects aggressively.
- Another Home Assistant instance, or the upstream CLI, still connected.

Power-cycling the light frees the connection and triggers a fresh burst of
advertising, which also helps Home Assistant rediscover it. A provisioned light
advertises intermittently, so a device missing from a single scan is not
necessarily gone.

### Discovery offers devices that are not Godox lights

Discovery matches the Bluetooth Mesh service UUIDs only, so any mesh node in
range may appear. This is deliberate: filtering on the advertised name would
fail silently for any model that names itself differently. The picker sorts
likely Godox devices to the top and hides nothing — except a light already
added, whose address (and those of every light provisioned onto its mesh) is
remembered so it is not offered again.

### Re-provisioning
<!-- derives-from: custom_components/godox_mesh/config_flow.py::GodoxOptionsFlow.async_step_reprovision_node @f6e9e62e56 -->

Factory reset the light and put it back into pairing mode — usually holding
the Bluetooth button until it flashes, the same as pairing with the Godox app —
then use **Configure → Reprovision a factory-reset light** and pick it. It goes
back at its old address and keeps its name, settings and entities. Removing
the integration entry instead deletes every light on it.

## How it works

The lights are Bluetooth Mesh nodes, not simple BLE peripherals. Commands are
encrypted Mesh Network PDUs sent over the standard Mesh Proxy service
(`0x1828`), addressed to each light's unicast address.

Light control uses a Telink vendor model (company `0x0211`, model `0x0000`).
The standard Bluetooth Mesh models are present on the node but are not wired to
the hardware, so they can be neither used for control nor trusted for state.

Commands are fire-and-forget on opcode `0x0211F0`. A separate status request is
answered on `0x0211F1`. [docs/consolidated/protocol.md](docs/consolidated/protocol.md) maps the command
set, the framing, the ranges the firmware enforces, and what is still unknown.

[docs/public-api/firmware-api.md](docs/public-api/firmware-api.md) documents Godox's firmware
distribution API, reverse-engineered from the Android app — how to look up and
download an image for any model by `radioId`, and why the images it serves for
these lights are not the ones you would want for protocol work.

## Beyond brightness and colour temperature

Everything the Godox app offers for a light-shaped device is exposed as an
entity, and which controls a given light gets is decided from Godox's own
per-model catalogue rather than from code. Counts are out of <!-- counts:lights -->186<!-- /counts --> mesh models:

| | Models | Where it appears |
|---|---|---|
| Colour temperature | <!-- counts:cct_range -->159<!-- /counts --> | `light` |
| Hue / saturation (HSI) | <!-- counts:hsi -->86<!-- /counts --> | `light` |
| Direct RGBW channels | <!-- counts:rgb -->81<!-- /counts --> | `light` |
| Effects | <!-- counts:effects -->177<!-- /counts --> | `light` effect list |
| Effect gear | <!-- counts:effects -->177<!-- /counts --> | `number` |
| Lighting gels | <!-- counts:gels -->70<!-- /counts --> | `select` |
| Green/magenta tint | <!-- counts:tint -->83<!-- /counts --> | `number` |
| Dimming curve | <!-- counts:dimming_curve_lights -->75<!-- /counts --> | `select` |
| Fan speed | <!-- counts:fan -->73<!-- /counts --> | `select` |
| Battery charge | <!-- counts:battery -->25<!-- /counts --> | `sensor` |
| Output mode + mains frequency | <!-- counts:control_modes -->10<!-- /counts --> | two `select`s, one command |
| Dimming smoothness | <!-- counts:smoothness -->12<!-- /counts --> | `select` |
| Accessory recognition | <!-- counts:attachment -->7<!-- /counts --> | `switch` |
| Second (selfie) colour-temperature range | <!-- counts:selfie -->2<!-- /counts --> | `select`, swaps the light's range |
| CIE xy colour | <!-- counts:xy -->40<!-- /counts --> | opt-in; `light` plus two `number`s |

Colour temperature is offered wherever a model's range spans more than one
value. The catalogue lists a colour-temperature mode for <!-- counts:lists_cct_mode -->183<!-- /counts --> models, but <!-- counts:fixed_5600 -->25<!-- /counts --> of
those are fixed at 5600 K and get no slider, and the RF1 has a range without
listing the mode.

<!-- derives-from: ST-11 @1486b88e70 -->
<!-- derives-from: docs/consolidated/vendor-app-vs-integration.md#effects @275372b098 -->
<!-- derives-from: docs/consolidated/vendor-app-vs-integration.md#gels @0652d50d9a -->
<!-- derives-from: docs/consolidated/vendor-app-vs-integration.md#dimming-curve @6c2a3dfa30 -->
<!-- derives-from: docs/consolidated/vendor-app-vs-integration.md#keeping-state @28379c45a5 -->
What is deliberately **not** covered, with reasons, is in
[docs/consolidated/models/model-support.md](docs/consolidated/models/model-support.md#not-implemented-and-why)
and [docs/consolidated/vendor-app-vs-integration.md](docs/consolidated/vendor-app-vs-integration.md):
pixel-light animations, the motorised-accessory commands, the per-effect
parameters beyond speed, and the colours of the RGB Fade, Flow and Chase
effects. Three
differences from the vendor app are worth knowing on the models they touch:

- **Dimming curve.** The select starts at *Light's own curve*, which can also be picked again later; while it is chosen, Home
  Assistant's colour-temperature commands leave the light's own curve alone
  (a TP or TPC light keeps its exponential default), where the app would send
  linear. SL RF lights are the exception: they reset to linear either way.
- **Gels.** The 3200 K / 5600 K base and the hue and saturation offsets the
  app offers are not exposed; the frame always carries 0 for them. Gel mode is
  part of the light's state, as an effect is: a brightness change, turn-on or
  0 % turn-off re-sends the gel, and a colour, colour temperature or effect
  leaves gel mode, after which the gel select shows *None*.
- **Controls used while a light is off.** A gel or a register setting (output
  mode, smoothness, accessory recognition) picked while Home Assistant shows
  the light off follows the light: where its MCU family is known it is sent,
  and the light shows on if that turns it on; where it is not known, a gel is
  held — gel mode with nothing sent — until the next turn-on (kept across a
  restart) and a register setting is sent at once, both as the app does. After a 0 % off a gel always lights
  the light, so it shows on
  ([polling.md](docs/consolidated/polling.md#controls-used-while-the-light-is-off)).

> [!NOTE]
> Colour, gels, tint and the newer effect frame have not been tested on
> hardware — both lights available are bi-colour. The *frames* follow the
> vendor app's byte layouts and are asserted as such in the tests (the few
> deliberate differences are in
> [vendor-app-vs-integration.md](docs/consolidated/vendor-app-vs-integration.md)),
> so they should be sound. What would benefit from a report on a colour model is
> narrower: channel rescaling, the gel number, and whether each model is
> classified into the right frame format.
> [docs/consolidated/models/model-support.md](docs/consolidated/models/model-support.md#how-much-of-this-is-trustworthy-without-a-light)
> says exactly which three things those are.

**Arbitrary frames** go out with `send_v2_command_raw` (or `send_payload` for
the variable-length V3 frames), for anything unmodelled.

The library is usable directly:

```python
from godox_mesh_bt import GodoxController, StatusTimeout

async with GodoxController(address, "mesh_state.json") as light:
    await light.set_hsi(hue=240, saturation=100, brightness=60)
    await light.set_params(brightness=80, cct=5600, gm=-10, supports_gm=True)
    await light.set_effect(10, brightness=60, speed=60, effect_version=1)
    await light.set_fan_mode(1)
    try:
        print(await light.request_status())
    except StatusTimeout:
        pass          # not every model answers
```

**Effects** appear in the light entity's effect list, named and per-model: an
SL200III Bi offers Lightning, Candle and Firework rather than a generic list.
<!-- counts:effects -->177<!-- /counts --> of the <!-- counts:lights -->186<!-- /counts --> known models ship effects. An unknown model falls back to a
small set named by number.

**Fan speed** appears as a `select` entity, for the <!-- counts:fan -->73<!-- /counts --> models that expose
controllable fan speeds over the protocol. Many lights have a cooling fan the
protocol cannot drive; those get no control. The fan cannot be read back, so
the entity shows the last speed selected.

See [docs/consolidated/commands.md](docs/consolidated/commands.md) for the full command set.

## How this was worked out

The protocol, the model table and the firmware behaviour were all reverse-engineered
from Godox's own app, firmware and public APIs. [docs/README.md](docs/README.md)
is the index: what to read in what order, and which documents are authoritative
where they overlap.

The publishable research inputs are committed under [ir/](ir/), distilled from
Godox's public API and firmware by the tools in `scripts/`, so the <!-- counts:lights -->186<!-- /counts -->-model capability table
regenerates from a clean checkout — `uv run python scripts/generate_capabilities.py`
should reproduce it byte-for-byte. Vendor firmware and the decompiled app are
not redistributed; the transformation and the checksums are.

## Repository layout

[docs/README.md](docs/README.md) maps the documentation and how it is derived;
[ir/repo.json](ir/repo.json) is the generated derivation graph — which tool
produces which file, and what each hand-written spot was written from.

## Development

The integration **vendors** the library into
`custom_components/godox_mesh/_lib/` rather than installing it from PyPI, so
this fork installs and runs without publishing anything. That copy is generated,
never hand-edited — after changing anything under `src/godox_mesh_bt`, run:

```bash
uv run python scripts/vendor_lib.py
```

`tests_ha/test_vendored_lib.py` fails if the two drift apart in either
direction.

### Tests

The library suite:

```bash
uv run pytest
uv run ruff check .
uv run ty check
```

The integration suite runs against a real Home Assistant, with the library
deliberately *not* installed so the tests exercise the vendored copy that
actually runs. Home Assistant requires Python 3.14+ while the library supports
3.10+, so its dependencies are kept out of `pyproject.toml`:

```bash
uv run --isolated --python 3.14 \
    --with-requirements requirements-ha-test.txt pytest tests_ha/ -q
```

## Trademarks and affiliation

**This project is not affiliated with, endorsed by, or sponsored by Godox
Photo Equipment Co., Ltd.**

"Godox" and the Godox logo are trademarks of Godox Photo Equipment Co., Ltd.
Product names such as SL200III, UL60Bi and ML100R are used here solely to
identify the hardware this software interoperates with — nominative use, not a
claim of origin, endorsement or association.

No Godox firmware, application code or other proprietary material is
redistributed by this repository. The research scripts fetch firmware images
from Godox's own public endpoints; what is published here is the
*transformation* and the *checksums*. The integration itself neither downloads
nor flashes firmware. See [docs/README.md](docs/README.md#what-is-deliberately-absent).

This software is independent, unofficial, and provided under the terms in
[LICENSE](LICENSE) — without warranty. Interoperability was achieved by
analysing Godox's publicly distributed application and firmware. Using it may
void your warranty; the firmware-flashing tooling in particular can render a
light unusable.

## Credits

Protocol work and the underlying library are
[mattharrison/godox-ul60bi-bt](https://github.com/mattharrison/godox-ul60bi-bt).

[ndricjaho/godox-mesh-ha](https://github.com/ndricjaho/godox-mesh-ha) covers
Godox TL-series RGB lights and independently documented the vendor protocol;
its findings on state readback match this project's.

Not affiliated with Godox or Telink Semiconductor.

## Licence

MIT — see [LICENSE](LICENSE). The Godox brand assets under
`custom_components/godox_mesh/brand/` are excluded: they are Godox's trademarks,
used to identify the hardware this integration controls. See [NOTICE](NOTICE).

## Upstream

Fork of [mattharrison/godox-ul60bi-bt](https://github.com/mattharrison/godox-ul60bi-bt).
That project is the Python library and command-line tool; this one is the Home
Assistant integration, plus the library changes it needed. For CLI and Python
API documentation, see upstream.

Tested here against an SL60II Bi and an SL200III Bi; the upstream library was
tested against a UL60Bi Lite.
