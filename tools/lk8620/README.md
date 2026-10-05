# Telink Bluetooth-chip firmware tools

Scripts for patching, checking and flashing the firmware of the Telink
Bluetooth chip in Godox mesh lights (LK8620, LK8720, LK8728B). The guide is
[docs/firmware/flashing/README.md](../../docs/firmware/flashing/README.md);
[walkthrough-lk8620.md](../../docs/firmware/flashing/walkthrough-lk8620.md)
runs them end to end with real output. The patch is not needed for status
readback: stock firmware already answers status requests with live values.

Run everything from the repository root.

| Script | What it does |
|---|---|
| `patch_status_readback.py [--chip C] [--keep-version] IN OUT` | Builds the patched image from a stock image identified by SHA-256; 65 bytes change on each chip. |
| `verify_patch.py CHIP STOCK PATCHED` | Runs 18 checks against the stock image and an independent rebuild; ends `ALL PASS`. |
| `ota_packets.py IMAGE` | Builds the OTA packet stream as the Godox app does; run directly, prints a summary of it. |
| `flash_ota.py IMAGE --state F --address A [--dry-run-out F] [--flash --i-understand-the-risk]` | Dry run by default; with both flags, writes the image over BLE on a mesh-logged-in connection. |
| `probe_readback.py --state F --address A [--set-then-read]` | Queries a light's BLE version, status, battery and MCU version and prints them decoded. |
| `patch_memread.py IN OUT` | Builds a debug LK8620 image with a RAM-read command (`FD 04`). |
| `memread.py --state F --address A --at ADDR [--length N]` | Reads BLE-chip RAM from a light running the `patch_memread.py` image. |
| `tc32asm.py` | Library: a 16-bit TC32 assembler checked against the disassembler; used by `patch_memread.py`. |

`verify_patch.py` and `tc32asm.py` need `tools/tc32/generate_sleigh.py`,
fetched once as described in [../tc32/README.md](../tc32/README.md). Scripts that
talk to a light need `bleak` and a `mesh_state.json`.
