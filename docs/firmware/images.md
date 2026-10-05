# Firmware images

What the firmware images themselves are: format, core, contents, and how to
tell one kind from another. Firmware evidence only; how the images are served
is in [../public-api/firmware-api.md](../public-api/firmware-api.md), and what
the code inside does is in [bt-chip.md](bt-chip.md) and [mcu/README.md](mcu/README.md).

## The Bluetooth image

```
sha256  aa56783357eae820be9af03e61d5bea3f816bc0f6e7ea52333411cdd5d7afb0c
size    148692
0000    5e80 0100 4101 5d01 4b4e 4c54 a002 8800   ^...A.].KNLT....
```

`KNLT` at offset 8 is `TLNK` byte-swapped: a Telink OTA image header. The dense
2-byte instruction stream from about `0x30` is **TC32**, Telink's own core — not
ARM Cortex-M. The image is consistent with the Telink mesh stack the vendor app
also carries (`com.telink.ble.mesh.*`).

## Bluetooth image versus MCU image

The two kinds have almost disjoint string vocabularies. The Bluetooth image is
Bluetooth Mesh plumbing throughout:

```
$$$telink_sig_mesh_sdk_V4.1.0.1$$$
app key decrypt error / device key decrypt error / invalid Network key index
PBGATT-IN / PBGATT-OUT / PROXY-IN / PROXY-OUT / USEROTA
segment rx timeout / rc seg block ack / tx segment busy / ttl invalid
SHA256 / prck256          GD_LED          MCU OTA
```

Company id `0x0211` appears 49 times; `GD_LED` is at `0x21ba6`, next to the
CRC8 table at `0x21bc4`.

| | LK8620 (Bluetooth) | Main MCU (UL150Bi II) |
|---|---|---|
| Strings | 492 | 1070 |
| Mesh-stack strings | 20 | 0 |
| Light-logic strings (bright/cct/fan/effect/dmx/pwm) | 0 | none; the logic is in code |
| Godox CRC8 table | `0x21bc4` | `0xe58c` (file offset) |
| Core | TC32 | ARM Cortex-M |
| Flash base | 0 | `0x08007000` (UL150Bi II); `0x0800c000` (LP family) |

`MCU OTA` is a string in the Bluetooth image, so the path for updating the main
MCU through the Bluetooth chip is present in the image. The same image also
carries an ASCII command set — `DVRESET`, `SLEEP`, `SWSON`, `SRCTEST`, each with
a `:OK` reply — none of which appears in the UL150Bi II MCU image; see
[bt-chip.md §9](bt-chip.md#9-gatt-and-the-fff0-side-channel).

## The CRC8 table in MCU images

The Godox CRC8 table is reflected CRC-8, polynomial `0x8C` (Dallas/Maxim
1-Wire); entry 255 is `0x35`. Searching the 17 MCU images that pair with the
LK8620 Bluetooth image for it (the 16 in `mcu_lk8620/` plus the UL150Bi II;
[below](#mcu-images-that-pair-with-the-lk8620-image)):

- **8 images** contain the full contiguous 256 bytes: MG1200R, LP400Bi,
  LP600Bi, LP1200Bi, LP400R, LP600R, LP1200R, and UL150Bi II.
- **9 images** match entries 0–254 exactly, then have one foreign byte before the
  final `0x35`:

  ```
  reference    … 0a 54 d7 89 6b 35
  group B      … 0a 54 d7 89 6b 22 35 …
  ```

  The inserted byte varies — `0x22` (TP, TPC, ML80Bi), `0x52` (ML100R), `0x82`
  (AD00-02) — and `0x35` always follows. No polynomial in either bit order gives
  entries 0–254 of `0x8C` with any of those at 255, so the odd byte is data, not
  table content. Its cause is not known.

## Telling a main-MCU image

1. **Vector table.** The first two little-endian words are an initial stack
   pointer in SRAM (`0x2000_0000` up) and a reset vector in flash
   (`0x0800_0000` up).
2. **CRC8 table.** Search for its first 255 bytes (starting
   `005ebce2613fdd83`). A hit places a Godox frame handler in the image. Match
   255 bytes, not 256: 9 of 17 images have a foreign byte before the last entry.

| Image | Cortex-M | CRC8 table |
|---|---|---|
| UL150Bi II `V1.02` | yes | `0xe58c` |
| `SL200RF_V113.bin` | yes (SP `0x20019a78`, reset `0x0800c2a1`) | `0x44870` |
| `SL300RF_V113.bin` | yes | `0x44884` |
| `LK8620_MESH_GD_v000066` | no — TC32 | `0x21bc4` |

## MCU images that pair with the LK8620 image

Sixteen products that run the same `LK8620_MESH_GD_v000066` Bluetooth image have
MCU images downloaded from the firmware API (`mcu_lk8620/`,
[inventory.md](inventory.md#full-listing)). The UL150Bi II also runs that
Bluetooth image; its MCU image came from the godox.com portal, not the API
([firmware-api.md](../public-api/firmware-api.md#godoxs-other-firmware-channels)).
All 17 are ARM Cortex-M and all carry the CRC8 table. Of those with a
contiguous table, LP400Bi and LP600Bi are the same size, 138,624 bytes — the
smallest to disassemble — and differ only in the model string, the `FD` product
byte and two calibration tables ([C2](mcu/c2.md#how-far-the-c2-results-reach)).
