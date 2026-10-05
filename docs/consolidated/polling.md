# Polling

How the Home Assistant integration reads a light. Polling is modelled as a
**lossy probe**: a request is sent and forgotten, every reply is received by one
handler whenever it comes, and a reply is used unless it falls in a window where
it cannot be trusted. Nothing waits for an answer, so there is no "in flight"
state and no timeout to handle.

Behaviour it rests on is cited by conclusion ID ([protocol.md § Behaviour](protocol.md#behaviour)).

## The model
<!-- derives-from: custom_components/godox_mesh/mesh.py::GodoxMeshLink.async_probe_status @c8f628f9e3 -->
<!-- derives-from: custom_components/godox_mesh/mesh.py::GodoxMeshLink._on_status @2882c011e2 -->
<!-- derives-from: custom_components/godox_mesh/mesh.py::GodoxMeshLink.note_command @f28494b52a -->
<!-- derives-from: custom_components/godox_mesh/light.py::GodoxLight._async_interval_poll @2c0505e7af -->
<!-- derives-from: custom_components/godox_mesh/const.py::PROBE_ANSWER_WINDOW_SECONDS @4eed9dbf4a -->
<!-- derives-from: custom_components/godox_mesh/const.py::POLL_COMMAND_GUARD_SECONDS @844c09adba -->
<!-- derives-from: custom_components/godox_mesh/const.py::FAILED_POLLS_BEFORE_UNAVAILABLE @51efb85a8e -->
<!-- derives-from: custom_components/godox_mesh/models.py::GodoxRuntimeData.note_poll @26c053e4e9 -->
<!-- derives-from: custom_components/godox_mesh/mesh.py::GodoxMeshLink._on_heard @f6d52dc684 -->
<!-- derives-from: RB-01 @7146695752 -->
<!-- derives-from: RB-03 @2dfd4353aa -->
<!-- derives-from: RB-04 @bc82b7060c -->
<!-- derives-from: RB-05 @e43ecad1bf -->
<!-- derives-from: RB-06 @36eb9aecaa -->
<!-- derives-from: RB-08 @7594f0b884 -->

**Probe.** Every poll interval the light entity asks its light for record `03`,
the MCU's most recent frame, which carries the current mode (RB-06). The probe is
only a write: the shared link is held for the write and released
(`mesh.py` `async_probe_status`). The time it went out is recorded per light.

**Reply handler.** Every status reply from every light, asked for or not, reaches
one handler (`mesh.py` `_on_status`). It records that the light was *heard*, and
then passes the reply to that light's entity **unless** either:

| Rule | Why |
|---|---|
| no probe went to that light in the last 2 s (`PROBE_ANSWER_WINDOW_SECONDS`) | a reply takes about 60 ms; a later one answers something older |
| a command to that light was issued after 0.5 s before the probe (`POLL_COMMAND_GUARD_SECONDS`) | until the MCU's report lands, the record holds the previous state or the command's echo (RB-03, RB-04) |

"Issued" is the moment the user acts, not the moment the frame goes out: the
entity notes a command before it waits for the link (`note_command`), so a reply
arriving in between is already inside the window.

**Availability.** A light is unavailable after three polls in a row with nothing
heard from it at all (`FAILED_POLLS_BEFORE_UNAVAILABLE`), counting every reading
that is on — state probes and battery polls alike (`GodoxRuntimeData.note_poll`).
With no reading on, nothing is counted and the light is never marked
unavailable; the settings form says so. Coming back from unavailable is also
what tells Home Assistant a light switched off by the power command may have
been through a power cut ([below](#switching-off-and-on)). A reply the handler drops still counts
as heard: the light answered. So do the segments of a long reply, which the
library does not reassemble (RB-08): a light whose current record is 9–13 bytes
is heard, though nothing is read from it.

**Readings.** A light has two, each with its own switch and interval: its
**state** (record `03`, and the mode record behind it; every 10 s by default)
and, on a battery model, its **battery** (record `A6`; every 60 s by default,
on by default). They are separate requests: one status request returns one
record, chosen by its end byte (RB-05), so battery cannot ride on a state probe.

That is the whole mechanism. The cases below are what it does in each situation.

## What happens when
<!-- derives-from: RB-08 @7594f0b884 -->
<!-- derives-from: RB-11 @f2ffe05ab7 -->
<!-- derives-from: RB-14 @275a13c9ae -->
<!-- derives-from: custom_components/godox_mesh/light.py::GodoxLight._async_interval_poll @2c0505e7af -->
<!-- derives-from: custom_components/godox_mesh/mesh.py::GodoxMeshLink._async_run @0e28b5cf1a -->
<!-- derives-from: custom_components/godox_mesh/sensor.py::GodoxBatterySensor.async_update @6fedd74ad7 -->

| Situation | Result |
|---|---|
| A reply arrives normally | Used |
| The user changes the light while a probe's reply is on its way | The reply is the light before the change: dropped (second rule) |
| A command from another control (tint, fan, effect gear, a second entity) went to the light just before a probe | Dropped (second rule) |
| Commands keep coming (a slider dragged, an automation stepping) | Every reply is dropped until they stop; the light stays available because it is heard |
| A reply comes late, or twice | Dropped if more than 2 s after the latest probe; within that it is used — at most 2 s old |
| Another light's reply | Goes to that light's own handler, under that light's windows |
| No reply at all — the light is unpowered or out of range | Nothing is used; after three silent probes the light is unavailable, and the next reply brings it back |
| The light's current record is `A7`–`AA` (an `F7` effect, a gel, colour on some families) | Record `03` comes back segmented (RB-08): its segments count as heard, nothing is decoded, and the light stays available showing what was last set |
| The light is busy resending a long reply (RB-14) | Its probes go unanswered for about 5 s; the next interval's probe is answered, long before three are missed |
| The gateway link itself fails to write | The probe counts as unanswered; the link's own reconnect logic handles the connection |
| The link is busy — provisioning, or a slow connect | A probe waiting for it has not been sent, so it counts from when it is written; the timer skips its ticks meanwhile rather than queue more probes, and the light stays available |
| A battery or version request gets no reply | It counts towards the light's availability, as a missed probe does, but not towards dropping the connection, which is only for writes that fail. The link stays held while such a request waits, up to 3 s |
| One battery reply is missed | The sensor keeps its last charge until the light is unavailable; the charge is also restored across a restart |
| A reply nobody asked for (the lights tested never sent one unprompted) | Dropped (first rule) |
| A light with no reading on | Never polled, never marked unavailable |

## What a used reply means
<!-- derives-from: custom_components/godox_mesh/light.py::GodoxLight._on_status @3afd41607f -->
<!-- derives-from: custom_components/godox_mesh/light.py::GodoxLight._apply_status @7b0ddbb2d8 -->
<!-- derives-from: FX-05 @9cdb501975 -->
<!-- derives-from: RB-15 @04e611381f -->
<!-- derives-from: PW-07 @285f8b8b60 -->
<!-- derives-from: RB-10 @f671c98ed2 -->
<!-- derives-from: RB-16 @678520a107 -->

| Record in the reply | Effect |
|---|---|
| `A0` colour temperature | brightness; colour temperature when "Include colour temperature" is on (off by default where a panel change does not reach the record, RB-16) and the light is in colour-temperature mode; then, on older-effect-frame models, no effect running (FX-05) |
| `A3` effect | brightness; on older-effect-frame models the effect and its gear (FX-05) |
| `A4` gel echo (RB-15) | brightness only |
| `A0` while the light entity is in gel mode | brightness only: the colour temperature there is the one from before the gel |
| anything else — a battery MCU's `A6`, say | nothing; a probe for the current mode's record is sent instead: `A0` in colour-temperature mode, `A3` during an older-frame effect, nothing in gel, colour or newer-frame effect mode |

Brightness 0 means off when the light switches off by brightness (PW-07), and
the last non-zero level is kept for turning on. With the power command, a poll
concludes nothing about on or off (RB-10). An effect symbol the model does not
list is ignored; one it lists ends gel mode, since the light is running an
effect.

## Switching off and on
<!-- derives-from: custom_components/godox_mesh/light.py::GodoxLight.async_turn_on @0453863353 -->
<!-- derives-from: custom_components/godox_mesh/light.py::GodoxLight.async_turn_off @ac1a4d2588 -->
<!-- derives-from: custom_components/godox_mesh/const.py::POWER_ON_SETTLE_SECONDS @08b2e2f387 -->
<!-- derives-from: custom_components/godox_mesh/select.py::GodoxColorChipSelect.async_select_option @6bce60615d -->
<!-- derives-from: custom_components/godox_mesh/light.py::GodoxLight._availability_changed @df7601e136 -->
<!-- derives-from: custom_components/godox_mesh/light.py::GodoxLight._async_gel_changed @779fd72244 -->
<!-- derives-from: custom_components/godox_mesh/light.py::GodoxLight._leave_gel @a783d36be5 -->
<!-- derives-from: docs/firmware/mcu-families.json @ffec2ab525 -->
<!-- derives-from: docs/apk/state.md#what-each-action-writes-and-sends @d8bdb9cc67 -->
<!-- derives-from: RB-10 @f671c98ed2 -->
<!-- derives-from: PW-05 @83da0ab41e -->
<!-- derives-from: ST-01 @3b35c3299b -->
<!-- derives-from: ST-04 @c486a9f28f -->
<!-- derives-from: ST-05 @a965c71b40 -->
<!-- derives-from: ST-06 @b1b1983eb9 -->
<!-- derives-from: ST-07 @531cf2b509 -->
<!-- derives-from: ST-09 @bd6bfb9617 -->

| Setting | Off | On |
|---|---|---|
| **0 % brightness** (default) | the current mode at 0 % — the gel, in gel mode | the mode at the last brightness |
| … with **also send power-on** | the same | from off: `FE 00`, 0.1 s, then the mode; while on: the mode |
| **Power command** | `FE 01` | `FE 00`, 0.1 s, then the mode, on every turn-on |

What each can and cannot see:

- **0 % brightness** is visible to a poll on a light that reports its
  brightness, including when it is set at the light's own brightness control
  on the families that report a panel change (ST-09).
- **The light's own power button** is not visible in any setting. It switches
  the MCU's power state, which is in no status record (RB-10), and it leaves the
  brightness where it was. So after it, Home Assistant still shows the light on,
  at its brightness, and a turn-on by brightness alone does not bring it back.
  "Also send power-on" exists for that: it adds `FE 00` to a turn-on from off.
- **Power command** state is not visible either, for the same reason; Home
  Assistant shows what it last sent. The flag is not saved, so a light
  switched off this way comes back on after a mains power cycle, in its saved
  state (ST-05, ST-07). A power cut shows only as the light going unavailable
  and then answering again, so when a light Home Assistant shows off by the
  power command becomes available again, it is shown on, at the brightness
  Home Assistant last sent — **where its firmware boots on**: `boots_on` in
  the capability table, from [mcu-families.json](../firmware/mcu-families.json),
  true for C1, C2, C4, C5 and C8. Not on the RS100Bi, RS100R and ML40Bi, which
  wait for their power key; not on the ML100Bi, which boots on only when its
  saved Quick Boot option says so; not on the UL150Bi II (C3), whose board
  inputs decide and which would come back at 0 % anyway; not on the LT1 (C7);
  and not where the family is unknown — most models — where Home Assistant
  keeps showing it off. Not after a 0 % off either, which the light saves:
  it comes back on but dark. How a light was switched off is kept across a
  restart of Home Assistant.
  - This needs at least one reading on (state or battery): with none the light
    is never marked unavailable, so nothing marks the cut. The settings form
    says so.
  - Any unavailability counts, not only a power cut: a light out of range, or
    a gateway that could not reach any light for three polls, is shown on when
    it answers again, though it may still be off.
  - It is shown in the state Home Assistant last sent, which is what the light
    saved unless the change came inside its save delay (ST-06; about 6 min on
    TP and TPC lights). In gel mode, a TP, TPC or SL RF light boots showing
    entry 0 of its gel table, not the gel it was sent (ST-07); Home Assistant
    still shows that gel.

While a light is off, tint, CIE xy, effect gear, the selfie range and the
dimming curve wait until it is on: each rides the light's own frame, which the
next turn-on sends.

**Gel mode** is part of the light entity's state, as an effect is. Picking a
gel puts it there (and ends a running effect); while in it, a brightness
change or turn-on re-sends the gel at the new brightness, and a 0 % turn-off
sends the gel at 0 % (PW-07), as the vendor app re-sends the mode it shows
with the one brightness every mode shares (ST-01). A colour, colour
temperature, effect (or the effect list's *Off*), CIE xy or colour-temperature
range sent by the light entity leaves gel mode (ST-04), and the gel select then
shows *None*; picking *None* there leaves it too, and the light entity sends
its colour if it is on. Tint and the dimming curve ride `F0`, so in gel mode
they wait for the next colour-temperature frame, as during an effect. The gel
select's state, and with it gel mode, is restored across a restart. A poll
never enters or leaves gel mode by itself, except that an older-frame effect
read back (FX-05) ends it.

### Controls used while the light is off
<!-- derives-from: custom_components/godox_mesh/models.py::while_off_action @c7d6c6806b -->
<!-- derives-from: custom_components/godox_mesh/models.py::GodoxRuntimeData.async_write_register @d0d6bbfaee -->
<!-- derives-from: custom_components/godox_mesh/select.py::GodoxColorChipSelect.async_select_option @6bce60615d -->
<!-- derives-from: custom_components/godox_mesh/light.py::GodoxLight._lit_by_command @9ab30d3d8a -->
<!-- derives-from: custom_components/godox_mesh/select.py::GodoxFanModeSelect.async_select_option @e8b9225e20 -->
<!-- derives-from: PW-05 @83da0ab41e -->
<!-- derives-from: PW-06 @4d2bf55cdd -->
<!-- derives-from: PW-07 @285f8b8b60 -->
<!-- derives-from: ST-10 @abe45607fc -->

The gel select and the register controls — control mode, mains frequency,
smoothness, accessory recognition — send a frame of their own. When one is used
while the light entity shows off, the rule is: **if the light says so, follow
the light.** Where what the light does with the frame is known, it is sent and
the light entity shows what the light does; where it is not, the change is held
and sent by the next turn-on, as the vendor app holds its edits (ST-10).

| Switched off by | Family | Gel (`F8`, or `F4`) | Register write (`FC`) |
|---|---|---|---|
| **0 % brightness** | any | sent at the brightness a turn-on restores; shown **on** | sent; stays off |
| **Power command** | C1 | sent; shown **on** | sent; stays off |
| | C4 | sent; shown **on** | sent; shown **on** |
| | C8 | sent; stays off (no gel handler; only `F0` and `F7` turn it on) | sent; stays off |
| | C2, C5 | sent; stays off (stored) | sent; stays off |
| | C3 | sent; stays off (not acted on) | sent; stays off (not acted on) |
| | unknown | **held** until the next turn-on | sent; stays off (as the app) |

- **0 % brightness** leaves the light on at 0, in every family (PW-07). A gel
  frame has to carry a brightness, and a non-zero one lights any light that
  handles it, so the family does not matter: the gel goes out at the brightness
  Home Assistant would restore, and the light entity shows on at it. The other
  choice, holding the gel, would keep Home Assistant showing off only by not
  doing what the user asked while the light could do it. A register write
  carries no brightness, and no family raises the brightness on one, so the
  light stays dark. For a light whose family is unknown this rests on the same
  assumption as switching it off at 0 % in the first place.
- **Power command, family known** (`while_off` in the capability table, from
  [mcu-families.json](../firmware/mcu-families.json)): the frame goes out, and
  the light entity follows what the family does with it (PW-05). A light that
  turns on at a register write comes on at the brightness it holds, which is
  the last one Home Assistant sent.
- **C3, the UL150Bi II:** an `F0` or `F3` while off lights it but leaves it off
  inside, so the next `FE 01` is ignored and `FE 00` restores the brightness
  from before, discarding the new one (PW-06). Showing it on would make the
  next turn-off fail; showing it off would hide a lit light. Such a frame is
  held instead. Neither control sends one: the UL150Bi II has no gel handler
  and does not dispatch `FC`, so both are sent and it stays off.
- **Power command, family unknown** (every model without a published MCU image
  or an identified board): held. Holding a gel is gel mode with nothing sent:
  the light entity is in gel mode, so the next turn-on sends the gel in place
  of the colour frame, at the turn-on's brightness, unless the turn-on asks
  for a colour or an effect, which leaves gel mode. A register write is sent at
  once, as the vendor app sends device settings whatever it believes (ST-10);
  on a light that turns on at one (C4 does), that lights it unseen, as with
  the app.
- Where a gel is sent and the light stays off (C2, C5, C8, C3), the light
  entity is in gel mode all the same, and its next turn-on sends the gel again.
- Gel mode is restored across a restart from the gel select's state, so a held
  gel survives one and the next turn-on sends it.
- The fan select's `F5` is sent whatever the light entity shows: no examined
  family turns on at it.
- The gel select exists on the <!-- counts:gels -->70<!-- /counts --> models whose catalogue lists gels, none of them tested.

## What a poll can see, by family
<!-- derives-from: custom_components/godox_mesh/light.py::GodoxLight._mode_record @8c04aa0b57 -->
<!-- derives-from: ST-08 @985732b5ab -->
<!-- derives-from: ST-09 @bd6bfb9617 -->
<!-- derives-from: RB-12 @b8b0a99040 -->
<!-- derives-from: RB-16 @678520a107 -->

A poll reads what the MCU last wrote, and families write very different things
(ST-08, ST-09). The entity applies a reply only if its record is `A0`, `A3` or
`A4` (`BRIGHTNESS_RECORDS`). If record `03` holds anything else, it asks for
the record that holds its current mode: `A0` in colour-temperature mode, `A3`
during an effect on an older-frame (`F3`) model, and nothing otherwise
(`light.py` `_mode_record`). In a colour mode `A0` holds the last
colour-temperature state, and a newer-frame (`F7`) light never writes `A3`, so
falling back to either would apply a stale record.

- **SH79F6442P** (the two tested lights): every command and every panel
  brightness change lands in a record; a panel colour-temperature change only
  on the SL60II Bi (RB-16). This is what readback was designed and tested
  against.
- **C1**: every command lands; a panel change only on TP and TPC lights. In
  HSI, RGB, gel, xy or effect mode the current record is `A1`, `A2`/`A9`, `A8`,
  `AA` or `A7`, which the entity does not decode, so nothing is read back in
  those modes.
- **C2, C8**: commands and panel changes land, after the light's save delay;
  colour and effect modes as C1.
- **C3**: echoes only, so a poll confirms what was sent and nothing else.
- **C4**: only an effect command's echo, in `A7`, which the entity does not
  decode; nothing else (RB-12).
- **C5, C6, C7**: nothing; the records hold boot values (RB-12).

Readback defaults off for every model without a live record
([model-notes.json](models/model-notes.json)). Reading colour, gel and `F7`
effect state would mean decoding those records (ST-08).

## Start-up
<!-- derives-from: VR-01 @9eb521c451 -->
<!-- derives-from: custom_components/godox_mesh/light.py::GodoxLight._async_read_versions @a250690be3 -->
<!-- derives-from: VR-02 @5250beb4f3 -->

The saved state is restored first, then the light is probed, so a reply wins
over the saved state. The Bluetooth and MCU versions are read for every light in
the background (VR-01, VR-02), and read again when a light that did not answer
both comes back from unavailable.

## Not handled
<!-- derives-from: PW-05 @83da0ab41e -->
<!-- derives-from: PW-07 @285f8b8b60 -->
<!-- derives-from: ST-05 @a965c71b40 -->
<!-- derives-from: ST-08 @985732b5ab -->
<!-- derives-from: ST-09 @bd6bfb9617 -->

- The light's own power button, in any setting (above).
- With the power command, a light that loses mains power comes back on unseen
  where its firmware is not known to boot on — most models — or where no
  reading is on (ST-05; above).
- Newer-effect-frame models: effect readback (their effect record is `A7`,
  ST-08, which the entity does not decode).
- Whether brightness 0 works as off on a model whose MCU firmware is neither
  published nor tested — most models, colour lights among them (PW-07: tested
  on an SL60II Bi, read from code in the published families).
- Readback in colour, gel and `F7` effect modes: their records are not decoded (above).
- Timings on any model but the SL60II Bi (RB-03, RB-04, RB-14): other families
  report on their own schedule (ST-09) and get the same 0.5 s guard;
  [standing.md](standing.md) says where each finding has been
  checked.
