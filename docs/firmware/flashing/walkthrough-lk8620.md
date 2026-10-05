# Walkthrough: patching and flashing an LK8620 light

This runs the procedure from [README.md](README.md) on the LK8620 image, the
chip in the SL200III Bi, SL60II Bi and 112 other products. The LK8720 and
LK8728B follow the same steps with their own image and hashes.

Each step is marked:

- **Ran** — the command was run for this page, against a local copy of the
  stock image, writing only to `/tmp/lk-walk/`. The output shown is the real
  output.
- **Reference** — the command talks to the network or to a light and was not
  run for this page. Where output is shown, it is the format the script prints,
  not a captured run.

All commands run from the repository root.

## 0. Setup (Reference)

`verify_patch.py` needs the TC32 opcode table next to the disassembler:

```bash
curl -sL https://raw.githubusercontent.com/trust1995/Ghidra_TELink_TC32/master/generate_sleigh.py \
  -o tools/tc32/generate_sleigh.py
mkdir -p /tmp/lk-walk
```

Flashing and probing also need `bleak` (`uv run --with bleak …`) and a
`mesh_state.json` with the light's mesh keys.

## 1. Fetch the stock image (Reference)

Either fetch the whole corpus, which checks sizes and known SHA-256s:

```bash
uv run python scripts/fetch_firmware.py --into nocommit/firmware
```

or fetch just this image from its `downloadURL` in
`ir/firmware-coverage.json` (no headers are needed for the
download):

```bash
curl -sSL https://www.godox.net/godox/api/doc/download/1680457224855552 \
  -o nocommit/firmware/bt-bins/LK8620_MESH_GD_v000066_20250403_beta.bin
```

## 2. Check its SHA-256 (Ran)

```console
$ shasum -a 256 nocommit/firmware/bt-bins/LK8620_MESH_GD_v000066_20250403_beta.bin
aa56783357eae820be9af03e61d5bea3f816bc0f6e7ea52333411cdd5d7afb0c  nocommit/firmware/bt-bins/LK8620_MESH_GD_v000066_20250403_beta.bin
$ ls -l nocommit/firmware/bt-bins/LK8620_MESH_GD_v000066_20250403_beta.bin
-rw-r--r--  1 binary  staff  148692 Sep  7 11:10 nocommit/firmware/bt-bins/LK8620_MESH_GD_v000066_20250403_beta.bin
```

The hash matches the pinned stock hash for `LK8620` and the size matches
`fileSizeBytes` (148692).

## 3. Build the patched image (Ran)

```console
$ uv run python tools/lk8620/patch_status_readback.py \
    nocommit/firmware/bt-bins/LK8620_MESH_GD_v000066_20250403_beta.bin /tmp/lk-walk/LK8620_patched.bin
chip                : LK8620
readback trampoline : 0x09da8 (0xFD forwards to MCU)
refresh trampoline  : 0x09e64 (MCU B0 A0 -> 0xFD)
reported version    : 0x66 -> 0x01 (app offers stock as restore)
bytes changed       : 65
input  sha256       : aa56783357eae820be9af03e61d5bea3f816bc0f6e7ea52333411cdd5d7afb0c
output sha256       : 17c385076ee344754a2ec636bdbefba6e97e9600d615645d8b308038e4297f2b
```

The chip was identified from the input hash, so no `--chip` was needed. The
output hash matches the pinned patched hash.

## 4. Verify it (Ran)

```console
$ uv run python tools/lk8620/verify_patch.py LK8620 \
    nocommit/firmware/bt-bins/LK8620_MESH_GD_v000066_20250403_beta.bin /tmp/lk-walk/LK8620_patched.bin
=== LK8620  readback@0x09da8  refresh@0x09e64 ===
  [PASS] matches an independent rebuild
  [PASS] same length
  [PASS] KNLT intact
  [PASS] length field == file size
  [PASS] all changes are in the patch regions  65 bytes
  [PASS] trailing image checksum is consistent  stored 0x122057cf computed 0x122057cf
  [PASS] stock image checksum verifies with the same rule
  [PASS] 0xFD detour is a tjl to readback trampoline  tjl 0x09da8
  [PASS] readback forwards to enqueue
  [PASS] readback returns to detour+4
  [PASS] 0xB0 detour is a tjl to refresh trampoline  tjl 0x09e64
  [PASS] refresh forwards to enqueue
  [PASS] refresh returns into the B0 handler
  [PASS] refresh restores r3 (B0 subtype)
  [PASS] refresh computes &fd_frame via pc-relative add
  [PASS] FD-01 status frame embedded in refresh trampoline
  [PASS] no external branch into either trampoline (besides detours)  []
  [PASS] reported version downgraded to 0x01  0x66 -> 0x01
  ALL PASS
```

The same two steps on the LK8720 and LK8728B images also give 65 bytes,
`ALL PASS`, and the pinned patched hashes.

## 5. Inspect the diff (Ran)

```console
$ cmp -l nocommit/firmware/bt-bins/LK8620_MESH_GD_v000066_20250403_beta.bin /tmp/lk-walk/LK8620_patched.bin | wc -l
      65
```

Grouped into runs of consecutive changed bytes:

```console
$ uv run python - <<'EOF'
s = open("nocommit/firmware/bt-bins/LK8620_MESH_GD_v000066_20250403_beta.bin", "rb").read()
p = open("/tmp/lk-walk/LK8620_patched.bin", "rb").read()
d = [i for i in range(len(s)) if s[i] != p[i]]
runs, start = [], d[0]
for a, b in zip(d, d[1:] + [None]):
    if b != a + 1:
        runs.append((start, a)); start = b
for a, b in runs:
    print(f"0x{a:05x}-0x{b:05x} {b-a+1:3d}  {s[a:b+1].hex()} -> {p[a:b+1].hex()}")
EOF
0x02f34-0x02f37   4  7b4801ab -> 0690389f
0x03026-0x03026   1  66 -> 01
0x03282-0x03285   4  0178e0a2 -> 0690ef9d
0x09da8-0x09dac   5  306504ec15 -> 21f409fc28
0x09dae-0x09dbd  16  ff97899e080b2a2a1a21614809f22248 -> 00a200a30490c99b7b4801abf997bd98
0x09e64-0x09e83  32  f065816003ec0eec15ec210ce24900aa03c001a040020160f06da24900aaf8c0 -> 057008a100a200a304906c9ba0a30178e0a2f997069a0000fd01ffffffffa095
0x244d0-0x244d2   3  a22021 -> cf5720
```

| Run | What it is |
|---|---|
| `0x02f34`, 4 bytes | `0xFD` handler detour |
| `0x03026`, 1 byte | reported version, `0x66` → `0x01` |
| `0x03282`, 4 bytes | `0xB0 A0` handler detour |
| `0x09da8`–`0x09dbd`, 21 of 22 bytes | readback trampoline (the byte at `0x09dad` is `0xEC` before and after) |
| `0x09e64`–`0x09e83`, 32 bytes | refresh trampoline, 2 bytes of alignment padding, and the `FD 01 FF FF FF FF A0 95` frame |
| `0x244d0`–`0x244d2`, 3 of 4 bytes | trailing checksum, now `0x122057cf` (the top byte is `0x12` before and after) |

4 + 1 + 4 + 21 + 32 + 3 = 65.

The disassembler shows the detour and the readback trampoline:

```console
$ uv run python tools/tc32/tc32dis.py /tmp/lk-walk/LK8620_patched.bin 0x02f34 4
  002f34  0690389f  tjl 0x09da8
$ uv run python tools/tc32/tc32dis.py /tmp/lk-walk/LK8620_patched.bin 0x09da8 0x16
  009da8  21f4      tshftl r1, r4, #16
  009daa  09fc      tshftr r1, r1,
  009dac  28ec      tadd r0, r5, #0
  009dae  00a2      tmov r2, #0
  009db0  00a3      tmov r3, #0
  009db2  0490c99b  tjl 0x0e548
  009db6  7b48      tloadrb r3, [r7, #1]
  009db8  01ab      tcmp r3, #1
  009dba  f997bd98  tjl 0x02f38
```

The first five instructions are the stock forward path's argument setup, copied
from `0x02eca`; `0x0e548` is the UART enqueue to the MCU; the next two are the
instructions the detour displaced; the last returns to `0x02f38`.

And the refresh trampoline:

```console
$ uv run python tools/tc32/tc32dis.py /tmp/lk-walk/LK8620_patched.bin 0x09e64 0x16
  009e64  0570      tadd r0, pc, #20
  009e66  08a1      tmov r1, #8
  009e68  00a2      tmov r2, #0
  009e6a  00a3      tmov r3, #0
  009e6c  04906c9b  tjl 0x0e548
  009e70  a0a3      tmov r3, #160
  009e72  0178      tadd r0, sp, #4
  009e74  e0a2      tmov r2, #224
  009e76  f997069a  tjl 0x03286
```

`r0` points at the 8-byte frame at `0x09e7c`, `r3` is restored to `0xA0`, and
the return lands at `0x03286`, after the detour.

## 6. Build the OTA stream (Ran)

```console
$ uv run python tools/lk8620/ota_packets.py /tmp/lk-walk/LK8620_patched.bin
image      : 148692 bytes, sha256 17c385076ee34475…
packets    : 9294 data + version/start/end
operations : 9298 (9297 writes, 1 read)
first data : 00005e80010041015d014b4e4c54a00288001fb1
last  data : 4d24cf572012ffffffffffffffffffffffffe2bd
end  cmd   : 02ff4d24b2db
stream sha : 518a0c90d241ef957618391e9209ee892d5c57d986490f4c2d37d399da6e58a5
```

148692 bytes is 9293 full packets and one of 4 bytes. The last packet, index
`0x244d`, carries exactly the four checksum bytes (`cf572012`, little-endian
`0x122057cf`) and 12 bytes of `FF` padding. The end command is `02 FF`, index
`4d 24`, and its complement `b2 db`.

The flasher's dry run writes the same stream to a file. `--state` and
`--address` are required even here, but are not used or opened:

```console
$ uv run python tools/lk8620/flash_ota.py /tmp/lk-walk/LK8620_patched.bin \
    --state mesh_state.json --address AA:BB:CC:DD:EE:FF --dry-run-out /tmp/lk-walk/ota_writes.bin
image      : 148692 bytes, 9294 data packets
sha256     : 17c385076ee344754a2ec636bdbefba6e97e9600d615645d8b308038e4297f2b
wrote raw write-stream to /tmp/lk-walk/ota_writes.bin (185890 bytes)
stream sha : 518a0c90d241ef957618391e9209ee892d5c57d986490f4c2d37d399da6e58a5

DRY RUN — no device touched. Pass --flash --i-understand-the-risk.
```

185890 bytes is `00 FF` and `01 FF` (4), 9294 packets of 20 (185880), and the
6-byte end command. The stream hash matches `ota_packets.py`'s.

## 7. Flash (Reference)

Close the Godox app and any other client first; the light accepts one
connection at a time. `--address` is the light's BLE address (a MAC on Linux
and Windows, a CoreBluetooth UUID on macOS).

```bash
uv run --with bleak python tools/lk8620/flash_ota.py /tmp/lk-walk/LK8620_patched.bin \
  --state mesh_state.json --address <BLE-ADDRESS> \
  --flash --i-understand-the-risk
```

The script connects with the mesh keys, subscribes to OTA notifications, sends
one status request to open the OTA gate, writes the stream with 12 ms between
packets (progress every 500 packets), sends the end command, waits 2.5 s, and
prints any OTA notifications. It ends with
`VERIFY: query FD 02 — the reported BLE version must change.`

## 8. Confirm with FD 02 (Reference)

The request is `build_v2_command(0xFD, 0xFF, bytes([2]))`, which is
`fd02ffffffffff56`. `probe_readback.py` sends it along with the status,
battery and MCU-version queries:

```bash
uv run --with bleak python tools/lk8620/probe_readback.py \
  --state mesh_state.json --address <BLE-ADDRESS>
```

Its version line reads, for the patched image:

```
  FD 02 version                      AF20 version  reported=1  <-- PATCHED
```

and the verdict section shows `firmware: PATCHED`. The raw reply is
`AF 20 00 00 01 FF FF 93` (CRC computed with `godox_mesh_bt.protocol.checksum`).
On stock v66 the line reads `reported=102  (stock)` and the reply is
`AF 20 00 00 66 FF FF 4C`.

If the version has not changed, the light is still on its previous image; flash
again from step 7.

## 9. Restore stock (Reference)

Flash the stock image the same way:

```bash
uv run --with bleak python tools/lk8620/flash_ota.py \
  nocommit/firmware/bt-bins/LK8620_MESH_GD_v000066_20250403_beta.bin \
  --state mesh_state.json --address <BLE-ADDRESS> \
  --flash --i-understand-the-risk
```

then run `probe_readback.py` again: the version line reads `reported=102
(stock)`. Alternatively, if the light is in the Godox app's mesh, accept the
firmware update the app offers.
