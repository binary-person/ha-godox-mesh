<!-- live-record radioId=003F -->
# SL200III Bi: live hardware record

What this light did in earlier bench sessions. **It has not been re-tested
since the cache mechanics in [sl60iibi.md](sl60iibi.md) were worked out**, so
the captures below are the original frames and values, re-read with that
knowledge. Where a conclusion depends on the re-reading, it says so. The
sessions were not dated; all took place before 2026-09-22. Most were recorded
as values, not frames, and no capture log survives.

| | |
|---|---|
| Model | SL200III Bi, `radioId` 003F |
| Bluetooth chip | LK8620; firmware versions per session under [Versions](#versions) |
| MCU | Sinowealth SH79F6442P (8051), identified from the board by its owner — the same MCU as the SL60II Bi. No firmware published. |
| Setup | macOS host, `bleak` over CoreBluetooth (the address is a CoreBluetooth UUID, not a MAC); provisioned with this library's `godox-mesh provision` |
| Advertising | name `GD_LED`, Mesh Proxy service `0x1828`; proxy service data `00` + 8 bytes, checked to equal `k3(net_key)` (the Network ID) |

Advertising is bursty: three separate 15-second scans saw nothing, and a scan
immediately after power-cycling the light found it at once.

## Versions

**Firmware predicts:** `FD 02` returns the version compiled into the running
Bluetooth image (`0x66` for the stock LK8620 `v000066`,
[§4.2](../firmware/bt-chip.md#42-fd-02-ble-version-0x3016)); `FD 03` returns the
MCU version block, `AF 30 00 00 00 FF FF` with the block's ROM default
([§4.3](../firmware/bt-chip.md#43-fd-03-mcu-version-0x2f44-and-the-block-at-0x84b15c)).

**Recorded** (values, not frames):

- `FD 02`: `0x42` (66) before the stock `v000066` image was flashed, and
  `0x66` (102) after it ([Flashing](#flashing)). The notes of the other
  sessions record "66" without saying whether that is `0x42` or `0x66`, so
  which image each of them ran is not known. A patched image that reports 1
  was also tested ([What the patched Bluetooth image changed](#what-the-patched-bluetooth-image-changed)).
- `FD 03`: unset, recorded as `0xFF`, not the ROM default's `00`.

## Captures

Commanded values, polled after the command (the record kept values, not
frames, except for one example):

```
commanded 75 %/5600 K, 15 %/2800 K, 100 %/6500 K, 55 %/4500 K, 20 %/3000 K
  -> each read back as commanded
example frame recorded as a "command echo":   a0 64 41 32 00 00 00
```

Panel changes. Brightness was polled while someone turned the light's own
knob; 77 % was a target they were asked to hit, and the reading showed it
exactly. Times are from the start of the capture:

```
t= 1.5 s  31 %      t=22.5 s  77 %
t=18.6 s  46 %      t=26.3 s  75 %
t=20.5 s  63 %      t=28.2 s  39 %, then 10 %, then 5 %

example frame recorded as a "panel write":    a0 4d 38 00 ff ff 01   (77 %)
panel CCT 3000 K, 2800 K and back  ->  byte 2 stayed 0x38 (5600 K) throughout
```

## Re-reading

- **The "commanded values read back exactly" result was the echo.**
  `a0 64 41 32 00 00 00` ends in the `F0` command's own tail (`32`, curve `00`,
  tint `00`, tenths `00`) — the form the MCU writes when it copies a received
  command ([sl60iibi.md § Who writes the cache](sl60iibi.md#who-writes-the-cache)).
  An echo matches the command by construction, so these captures do not show
  what the light itself reported.
- **Panel brightness is reported live**, in the MCU's report form
  (`… ff ff 01`).
- **Panel colour temperature is not.** In the report form, byte 2 held `0x38`
  across real changes to 3000 K and 2800 K, and byte 3 was `0x00` where the
  SL60II Bi reports `0x32`. Whether `0x38` is a stale value or a constant
  cannot be told from these captures.

## The records

`FD 01` with each end byte, stock firmware, as recorded (contents were noted
as descriptions; no frames survive except as quoted):

| Request end byte | Recorded content |
|---|---|
| `A0` | the brightness and colour-temperature record in the captures above |
| `A1`, `A3`, `A4` | unchanged by anything tested |
| `A2` | unchanged in testing |
| `A5` | empty (`ff` filled) |
| `A6` | battery: state 1, 100 % |
| `A7`–`AA` | no reply |

`A1`–`A6` were byte-identical between a reading taken at 40 %/3200 K and one
taken at 5 %.

Also recorded:

- **End byte `FF`.** Two earlier notes disagree. One records **no reply at
  all** to a request with its end byte padded to `FF`. The other records the
  reply to such a request as `a0 0a 1b 32 ff ff 01 f9` (10 %, 2700 K, with its
  CRC), unchanging.
- **After a factory reset.** One note records the `A0` record as empty until
  the first command or panel change filled it; the other records
  `a0 0a 1b 32 ff ff 01 f9` on a factory-reset light.
- **A reply kept arriving until acknowledged** with `0xE0`, and in one test was
  taken as the answer to a later query, giving a false reading. Which record
  was being read is not recorded.

Re-read against the SL60II Bi, which was tested with segment reassembly and
with a log of every inbound message:

- On the SL60II Bi, `A7`–`AA` are longer than one network PDU and arrive
  segmented. A reader that cannot reassemble segments sees no reply, so "no
  reply" here does not show that the SL200III Bi lacks these records.
- On the SL60II Bi, only those segmented replies are resent (for about five
  seconds, waiting for a segment acknowledgement); an 8-byte reply is never
  resent. The resent reply above may have been a segmented one; the notes do
  not say.
- On the SL60II Bi, `A3` is the last effect and changes when an effect is set.
  The notes do not record an effect being set on this light, so "unchanged"
  does not test that.
- On the SL60II Bi, end byte `FF` returns a repeat of the previous reply.

## Standard SIG models

Queries sent to the standard models and to the Config and Health servers,
decrypted with the app key (models) or device key (Config Server):

| Query | Opcode | Raw reply | Reading |
|---|---|---|---|
| Generic OnOff Get | `8201` | `820401` | ON |
| Generic Level Get | `8205` | `8208ff7f` | `0x7fff` |
| Light Lightness Get | `824B` | `824effff` | 65535 |
| Light CTL Get | `825D` | `8260ffff204e` | lightness 65535, temp 20000 K |
| Light CTL Temperature Range Get | `8262` | `8263002003204e` | 800–20000 K |
| Generic Power OnOff Get | `8211` | `821201` | OnPowerUp = 1 |
| Generic Default Transition Get | `820D` | `821041` | default transition |
| Config Default TTL Get | `800C` | `800e0a` | TTL 10 |
| Config Relay Get | `8026` | `80280105` | relay enabled |
| Config Beacon Get | `8009` | `800b01` | beacon enabled |
| Health Attention Get | `8004` | `800700` | timer 0 |
| Health Period Get | `8034` | `803700` | divisor 0 |
| Health Fault Get | `8031` + `1102` | `05001102` | company `0x0211`, no faults |

No reply at all, as recorded: Sensor Descriptor Get `8230`, Sensor Get
`8231`, Sensor Cadence Get `8234`, Generic Battery Get `8223`, Generic Power
Level Get `8215`, Scene Get `8241`, Scene Register Get `8244`, Light HSL Get
`826D`, "Light Lightness Range Get" `824D`, "Light CTL Default Get" `8263`,
Light LC Mode Get `8291`. Two of these opcodes are not the named Get messages:
`824D` is Light Lightness Set Unacknowledged and `8263` is Light CTL
Temperature Range Status, so neither silence tests the model it names.

The CTL temperature range reads 800–20000 K, not this light's 2800–6500 K.

Vendor writes do not change what the standard models report:

```
vendor set_params(brightness=20)  ->  Light Lightness Get still reads 65535
vendor set_params(cct=3000)       ->  Light CTL Get still reads temp 20000
vendor power_off()                ->  Generic OnOff Get still reads ON
```

Standard writes change what the standard models report:

```
Light Lightness Set 0x8000        ->  reads back 32768
Light CTL Set 0x8000 / 3000K      ->  reads back (32768, 3000)
Generic OnOff Set OFF             ->  reads back OFF, lightness 0
```

Standard writes do not change the light. Five steps about 8 s apart, with the
light watched throughout:

| Step | Command | Light |
|---|---|---|
| 1 | standard Generic OnOff Set OFF | no change |
| 2 | standard Generic OnOff Set ON | no change |
| 3 | standard Light Lightness Set 10 % | no change |
| 4 | standard Light CTL Set 100 % / 2800 K | no change |
| 5 | vendor 20 % / 6500 K | changed — dimmer, cooler |
| — | vendor 100 % / 5600 K | changed — brighter, warmer |

## Unsolicited traffic

About 75 seconds of listening in four windows: passive after connecting, after
a V2 brightness command, after a vendor probe, and while the light's own
controls were meant to be operated. **No frames arrived.** It was not
confirmed that the controls were actually touched during the last window. The
Secure Network Beacon was consumed during connection and is not in that count.

Re-read against the SL60II Bi, which publishes a Generic OnOff Status to
`0xFFFF` every 15.000 s: whether the tooling used here would have shown such a
publication is not recorded.

## A frame in the effect space

Sending `a6040142` (sub-command `0xA6`, valid CRC) as a probe
**set an effect on the light**. Clearing it took a re-provision.

## What the patched Bluetooth image changed

Nothing. With the patch that forwards `FD` to the MCU (reported version 1), a
panel change to 59 %/2800 K read `a0 3b 38 00 ff ff 01` — the same form as
stock, colour temperature byte `0x38` included. Commanded 45 %/3800 K and
80 %/5200 K both read back as commanded (values recorded, not frames; by the
re-reading above these were probably echoes). The light accepted and booted
the patched image, and debug images, and was restored to stock afterwards.
See [../firmware/flashing/README.md](../firmware/flashing/README.md).

## Flashing

The stock `LK8620_MESH_GD_v000066` image was flashed over the Telink OTA
characteristic, on a connection that had carried a mesh Network PDU first
([ota-login-gate.md](../firmware/flashing/ota-login-gate.md)), to this light
while it reported Bluetooth version `0x42`:

| | Before | After |
|---|---|---|
| `FD 02` version | 66 (`0x42`) | 102 (`0x66`) |
| `A0` record | `a0141e320000006e` (in echo form: the last command's own tail) | `a00a1b32ffff01f9`, the image's `.data` boot value ([§4.1](../firmware/bt-chip.md#41-fd-01-record-read-0x2fbe)) |
| Mesh provisioning | intact | intact |

The version changed and the `A0` record went back to the image's boot value,
so the light rebooted into the written image. Commanded values read back
afterwards as commanded, which by the [re-reading](#re-reading) shows only the
echo; panel brightness was reported live, and the panel colour temperature byte
stayed at `0x38` as before.

## Not yet tested on this light

Everything in [sl60iibi.md](sl60iibi.md) beyond the above: record `03`, effect
readback through `A3`, the echo/report timing, and effect speed handling. The catalogue gives this model 2 gears
for Flash Light and Lightning where the SL60II Bi has 3, so its flat effect
table differs.

## Results

One row per conclusion this record tests, read by `scripts/build_ir.py`.
`confirmed` is the only passing result; a `contradicted` result means the
conclusion must be narrowed or dropped (`tests/test_ir.py`).

The panel colour temperature ([Re-reading](#re-reading)) has no row: the
conclusion that panel colour-temperature changes reach the records is scoped to
the SL60II Bi because of it.

| Finding | Result | Where |
|---|---|---|
| [RB-11](../consolidated/protocol.md#rb-11-panel-brightness-changes-reach-the-records-and-are-visible-only-by-polling) | confirmed | [Re-reading](#re-reading) |
| [PW-02](../consolidated/protocol.md#pw-02-the-standard-generic-onoff-model-is-not-connected-to-the-light) | confirmed | [Standard SIG models](#standard-sig-models) |
| [VR-01](../consolidated/protocol.md#vr-01-fd-02-returns-the-bluetooth-firmware-version-compiled-into-the-image) | confirmed | [Versions](#versions) |

## Claims this record disproved

Earlier claims about this light that the record above contradicts. None is held
anywhere now; they are listed so they are not made again.

- "Commanded values read back exactly" — [Re-reading](#re-reading)
