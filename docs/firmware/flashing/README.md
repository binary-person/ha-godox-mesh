# Flashing the Bluetooth chip

Godox mesh lights carry a Telink Bluetooth SoC (LK8620, LK8720 or LK8728B)
beside the light's own MCU. This guide covers building a patched image for that
chip, checking it, writing it over Bluetooth, and putting stock firmware back.
The scripts live in [tools/lk8620/](../../../tools/lk8620/).
[walkthrough-lk8620.md](walkthrough-lk8620.md) runs the whole sequence on the
LK8620 image with real commands and output.

> [!NOTE]
> Paths beginning `nocommit/` are a local, gitignored directory that is not
> part of this repository. Godox's firmware images are theirs to distribute, so they are
> fetched locally rather than committed. The download URLs and sizes are
> committed in
> [ir/firmware-coverage.json](../../../ir/firmware-coverage.json).

## Current status

The patch makes the Bluetooth chip forward vendor status requests (`FD`) to the
MCU. Hardware testing showed stock firmware already answers those requests from
its cache with live values, so the patch is not needed for status readback, and
the one value it was aimed at did not change when it was flashed. What the
readback does show is in [live hardware records](../../live/README.md).

The flashing pipeline itself works on hardware: stock, patched and a debug image
have been written to an SL200III Bi (LK8620), and stock was restored afterwards.
Use it for firmware work.

## What the patch changes

`patch_status_readback.py` applies one combined patch. On every chip it changes
65 bytes.

| Change | Bytes | Effect |
|---|---|---|
| Detour at the `0xFD` handler entry | 4 | calls the readback trampoline |
| Readback trampoline | 22 | enqueues the request to the MCU over the UART, replays the two displaced instructions, returns into the handler |
| Detour at the `0xB0 A0` handler entry | 4 | calls the refresh trampoline |
| Refresh trampoline | 32 | enqueues an embedded `FD 01 … A0` frame to the MCU, restores `r3`, replays the displaced instructions, returns into the handler |
| Reported version | 1 | the immediate the `FD 02` reply is built from becomes `0x01` |
| Trailing image checksum | 4 | recomputed; see [The OTA mechanism](#the-ota-mechanism) |

That is 67 bytes written. On the LK8620 two of them already hold the new value
(one trampoline byte, one checksum byte), so 65 differ; the LK8720 and LK8728B
also come to 65.

Both trampolines sit over the heads of Telink demo-opcode handlers for vendor
model `0x0001`. The composition data binds only vendor model `0x0000`, so the
mesh stack never routes to them. The patcher finds these sites itself
(`find_dead_sites`).

How it behaves once flashed:

- **`FD` status.** The cached answer is still sent first; the forwarded request
  refills the cache when the MCU replies. Each answer therefore carries the
  value fetched by the previous query.
- **`B0 A0`.** The trampoline adds an `FD` to the MCU and then runs the stock
  handler unchanged. `B0 A0` is the MCU asking the chip to arm its reset
  one-shot ([bt-chip.md §6](../bt-chip.md#6-the-uart-link)).
- **`FD 02`.** The light reports version 1. The Godox app offers an update when
  the reported version is below the server's (`UpdateFirmwareItemBean
  .checkBtfVersionNeedUpdate`), so it offers stock as an update, which is one
  way to restore. `--keep-version` leaves the version alone.

The image header, including its own version byte at `0x23`, is untouched. The
per-chip offsets come from disassembly and are listed in
[bt-chip.md](../bt-chip.md).

## Which image for which light

| Chip | Stock image | Size (bytes) | Reports on `FD 02` | Products | `paVersion` |
|---|---|---|---|---|---|
| LK8620 | `LK8620_MESH_GD_v000066_20250403_beta.bin` | 148692 | `0x66` (102) | 114 | 0 |
| LK8720 | `LK8720_MESH_GD_v000066_20250403_beta.bin` | 148980 | `0x66` (102) | 62 | 1 |
| LK8728B | `LK8728B_MESH_GD_v000067_20260603_beta.bin` | 148884 | `0x67` (103) | 14 | 3 |

Product counts are the `supportRadioIds` of each entry in
`firmware-coverage.json`. Each chip has one image, shared by all its products.
Products without a Bluetooth-mesh image (flash triggers, controllers) have
nothing to patch.

`flash_ota.py` has been used on an LK8620 light only. It will not flash an
LK8720 as it stands. For `paVersion 1` lights (LK8720) the Godox app sends
`openPaUpgrade` (`FD 04`) before the OTA, and the LK8720 image needs it on the
same connection. Without it, the OTA start command records result 7, the light
notifies `06 FF 07` on the OTA characteristic, and the data it writes is
erased afterwards instead of being marked bootable
([bt-chip.md §10](../bt-chip.md#fd-04-on-lk8720-only)). The flasher never sends
`FD 04`. This is read from the firmware; no LK8720 has been flashed here.

## The tools
<!-- derives-from: tools/lk8620/flash_ota.py @ea42404c19 -->
<!-- derives-from: tools/lk8620/memread.py @33b8f6c4cc -->
<!-- derives-from: tools/lk8620/ota_packets.py @5878dabba6 -->
<!-- derives-from: tools/lk8620/patch_memread.py @6a0cf3b71d -->
<!-- derives-from: tools/lk8620/patch_status_readback.py @098088ebec -->
<!-- derives-from: tools/lk8620/probe_readback.py @c54a040881 -->
<!-- derives-from: tools/lk8620/tc32asm.py @b75f2a502b -->
<!-- derives-from: tools/lk8620/verify_patch.py @f45f838fb5 -->

All commands run from the repository root; `verify_patch.py` resolves its
imports relative to it. `verify_patch.py` and `tc32asm.py` (and so
`patch_memread.py`) need `tools/tc32/generate_sleigh.py`, fetched once as
described in [tools/tc32/README.md](../../../tools/tc32/README.md). Scripts that
talk to a light need `bleak` and a `mesh_state.json` holding the mesh keys (the
format is in the [project README](../../../README.md#use-existing-mesh-keys)).

| Script | Arguments | What it does |
|---|---|---|
| `patch_status_readback.py` | `[--chip C] [--keep-version] IN OUT` | Builds the patched image. The chip is taken from the input's SHA-256; an unknown SHA exits with status 2 unless `--chip` is given. It also refuses an input without the `KNLT` magic. Prints the trampoline sites, the version change, the byte count and both SHA-256s. |
| `verify_patch.py` | `CHIP STOCK PATCHED` | Runs 18 checks on a patched image and ends `ALL PASS` (exit 0) or `*** FAIL ***` (exit 1). All three arguments are required. |
| `ota_packets.py` | `IMAGE` | Library and command. A port of the app's `OtaPacketParser` and OTA commands; run directly it prints the packet count, the first and last data packets, the end command and the SHA-256 of the write stream. |
| `flash_ota.py` | `IMAGE --state FILE --address ADDR [--dry-run-out FILE] [--flash --i-understand-the-risk]` | Writes an image to a light over BLE. Without both `--flash` and `--i-understand-the-risk` it is a dry run that touches no device; `--dry-run-out` saves the exact write stream. `--state` and `--address` are required even for a dry run. |
| `probe_readback.py` | `--state FILE --address ADDR [--set-then-read]` | Queries `FD 02` (BLE version), `FD 01` status twice, battery and `FD 03` (MCU version), and prints each reply decoded, ending with `firmware: PATCHED` or `firmware: stock`. |
| `patch_memread.py` | `IN OUT` | Builds a debug image from stock LK8620 v66 only (SHA-checked) that adds a RAM-read command: `FD 04 <lo> <hi> FF FF <end>` returns `B7` and six bytes from `0x84hhll`. 83 bytes change. For investigation; reflash stock afterwards. |
| `memread.py` | `--state FILE --address ADDR --at ADDR [--length N]` | Reads BLE-chip RAM in `0x840000`–`0x84FFFF`, six bytes per request, from a light running the `patch_memread.py` image. |
| `tc32asm.py` | (library) | A TC32 assembler for 16-bit instructions: it searches the encoding space for the word the disassembler prints as the requested text, so its output always agrees with `verify_patch.py`'s disassembly. `patch_memread.py` uses it; `patch_status_readback.py` encodes its few instructions directly. |

## The OTA mechanism

The Telink OTA service is `00010203-0405-0607-0809-0a0b0c0d1912`; images are
written to its characteristic `00010203-0405-0607-0809-0a0b0c0d2b12` without
response. `ota_packets.py` builds the same byte stream as the Godox app:

1. `00 FF` (version) and `01 FF` (start), then one read whose result is
   discarded.
2. One 20-byte packet per 16 bytes of image: a little-endian `u16` index, 16
   bytes of image (the last packet padded with `FF`), and a CRC-16 over the
   first 18 bytes. The CRC is CRC-16/MODBUS: reflected, polynomial `0xA001`,
   initial value `0xFFFF`.
3. `02 FF`, the last index, and its ones' complement.

The light checks each packet's CRC as it arrives. At the end command it checks
two more things: the index sent against its own count of received packets, and
the image's last four bytes against the sum of the CRC-16s of every data packet
except the last. A mismatch in the sum is rejected with result code 7. The
last four bytes lie in the last packet, so writing them does not change the
sum; both patchers recompute them.

The OTA characteristic ignores writes until the same connection has carried a
mesh Network PDU. `flash_ota.py` connects with the mesh keys, sends one status
request, then writes the stream on that connection. The details are in
[ota-login-gate.md](ota-login-gate.md).

Differences from the app, all in how the light is reached:

| The app | `flash_ota.py` |
|---|---|
| Connects through the mesh proxy, sets Node Identity, reconnects to the target node | Connects straight to the given address |
| 6 ms between packets (12 ms on Huawei phones) | 12 ms |
| Retries a failed packet up to 10 times | No retry; a lost packet fails the image, so re-run from the start |
| Sends `openPaUpgrade` first for `paVersion 1` | Never sends it, so an LK8720 rejects the image (above) |

## What the light does with an image

- **Accepted.** The light reboots into the new image. Its `FD 02` version
  changes, and its status cache returns to the boot default
  (`a00a1b32ffff01f9`).
- **Rejected** (bad packet CRC, dropped packet, wrong checksum). The light keeps
  running its current image. `flash_ota.py` subscribes to the OTA
  characteristic's notifications and prints what arrives, which is where the
  result code appears.
- **Ignored** (no Network PDU on the connection). Every write succeeds at the
  GATT level and nothing happens.
- **Interrupted.** There is no resume. The light keeps its current image; run
  the flash again from the start.

Telink's OTA writes the new image to the inactive flash bank and marks it valid
only after a complete transfer, which is why a failed OTA leaves the old image
running. The exact bank addresses and boot-select logic have not been traced.

The app reports success on write success, write error and timeout alike, and
`flash_ota.py` prints `end command sent` in every case. The confirmation is the
version `FD 02` reports afterwards.

## Verifying an image

Before flashing, check two SHA-256s.

1. The stock image must match the pinned stock hash. The patch offsets are only
   valid for these exact images, and `--chip` bypasses the patcher's own check.
2. The patched image must match the pinned patched hash. The patch is
   deterministic, so any other value means a different input, a different
   patcher, or `--keep-version`.

Then run `verify_patch.py CHIP STOCK PATCHED`. It checks:

- the candidate equals an independent rebuild from the stock image;
- same length, `KNLT` magic intact, and the length field at `0x18` equals the
  file size;
- every changed byte is inside the two detours, the two trampoline windows, the
  version byte or the last four bytes;
- the trailing checksum is correct on the patched image, and the same rule holds
  on the stock image;
- each detour disassembles to a `tjl` into its trampoline, each trampoline
  calls the UART enqueue and returns to the instruction after its detour, the
  LK8720 readback trampoline re-issues `tmov r2, sp` after the call (LK8720
  keeps the request buffer in `r2`, which the call clobbers; LK8620 and LK8728B
  keep it in `r7`), the refresh trampoline restores `r3` to `0xA0`, computes the frame address with a
  pc-relative add, and carries the `FD 01` frame;
- no branch anywhere in the code region enters either trampoline window apart
  from the two detours;
- the reported version is `0x01`.

`verify_patch.py` rebuilds with the version downgrade, so an image built with
`--keep-version` fails its first and last checks by design.

### Pinned SHA-256s

These are the source of truth for the patched images (default options).

| Chip | Stock SHA-256 | Patched SHA-256 |
|---|---|---|
| `LK8620` | `aa56783357eae820be9af03e61d5bea3f816bc0f6e7ea52333411cdd5d7afb0c` | `17c385076ee344754a2ec636bdbefba6e97e9600d615645d8b308038e4297f2b` |
| `LK8720` | `cc8c48fc0d039f393298d611b2848e4fb882f8935a466bce641818de4efcea6d` | `ee33d4ef89b42c495b4e6461bfa661e0d8b67e3db7263562b52a5bc3a916cca5` |
| `LK8728B` | `ffba898f84c6bfc6d644c210b602082dbad3234dae3a8c0b06d012225ca36df3` | `8a4e0ae3081af98d1d9cf8df0f85db2357a080504e5fdf8fe8c4e5b6fba8a9d2` |

The stock hashes are also the ones `patch_status_readback.py` recognises
(`SHA_TO_CHIP`).

## Getting the stock image

`scripts/fetch_firmware.py` downloads every image listed in
`firmware-coverage.json` into `nocommit/firmware/bt-bins/` (and MCU images into
`nocommit/firmware/mcu_unsorted/`), checking each file's size and, where recorded, its
SHA-256. A single image can be fetched from its `downloadURL` in the same file;
the endpoint is described in
[firmware-api.md](../../public-api/firmware-api.md).

## Restoring stock

Either:

- **Flash the stock image** with `flash_ota.py`, exactly as for the patched one.
  Afterwards `FD 02` reports the stock version (`0x66` on LK8620 and LK8720,
  `0x67` on LK8728B).
- **Use the Godox app**, if the light is in the app's mesh. A light reporting
  version 1 is offered the stock image as an update; accepting it flashes
  Godox's own image. A light provisioned by this project is not visible to the
  app until it is reset and re-added there.

A light running the `patch_memread.py` debug image keeps its real version, so
the app does not offer an update; restore it with `flash_ota.py`.
