# The Bluetooth-mesh chip firmware

What the Telink chip that terminates the mesh on a Godox light does with each
frame, read out of its firmware. The primary image is **LK8620 v66**; **LK8720
v66** and **LK8728B v67** are covered as differences in
[§10](#10-lk8720-and-lk8728b).

This is the firmware evidence layer. Every claim cites an address in a named
image, and each one can be reproduced with the repository's disassembler (see
the [appendix](#appendix-reproducing-the-key-claims)). It says what the code
does, not what a light did. For observed behaviour see [../live/](../live/).
For what the phone app sends and expects, see
[../apk/README.md](../apk/README.md).

> [!NOTE]
> Paths beginning `nocommit/` are a local, gitignored directory and are **not
> part of this repository**. Godox's firmware is not redistributable. The paths are
> cited so that each finding says where it came from.

## Conventions

| Image | File | Size | SHA-256 (prefix) | Header `0x20..0x23` |
|---|---|---|---|---|
| LK8620 v66 | `nocommit/firmware/bt-bins/LK8620_MESH_GD_v000066_20250403_beta.bin` | 148 692 | `aa567833…` | `00 00 00 66` |
| LK8720 v66 | `nocommit/firmware/bt-bins/LK8720_MESH_GD_v000066_20250403_beta.bin` | 148 980 | `cc8c48fc…` | `00 01 00 66` |
| LK8728B v67 | `nocommit/firmware/bt-bins/LK8728B_MESH_GD_v000067_20260603_beta.bin` | 148 884 | `ffba898f…` | `00 03 00 67` |

- **ISA.** All three are TC32 (Telink's 16/32-bit core, not ARM Thumb). The
  reset word is `5e 80` (`tj 0xc0`), with `KNLT` at file `0x08` and the image
  length at `0x18`.
- **Addresses.** The images are linked flat at base 0, so a file offset *is* a
  code address. Unless an image is named, an address means LK8620 v66.
- **RAM** is at `0x84xxxx`. The `.data` section `0x843300..0x8438d8` is copied
  at reset from file `0x23ec4` (copy loop `0x00136..0x00148`, pool words at
  `0x001ac`/`0x001b0`/`0x001b4`). A RAM address `a` in that range therefore has
  its boot value at file `0x23ec4 + (a − 0x843300)`. RAM above `0x8438d8` is
  zeroed BSS.
- **Literal pools.** `tloadr rX, [pc, #imm]` loads the word at
  `((pc + 4) & ~3) + imm`. Where this document says "`0x3098` loads
  `0x8435fc`", that is the arithmetic it means.
- **"Only reference".** A claim that an address has only N references means N
  literal-pool loads of that address in the code region `0x0..0x21000`. Access
  through a base pointer plus offset would not appear in that count.
- **Evidence standard.** Every statement in the body is traced in the
  disassembly. Anything the code does not settle is left out of the body and
  listed as a question in [§12](#12-open-questions). That covers what a
  hardware register or a timer tick means, Telink SDK names, and MCU
  behaviour.
- **Ticks.** "Ticks" are counts of the system timer word `0x800740`. The
  timer's rate is one of the open questions.

## 1. Where the chip sits

```
phone ──mesh 0x0211F0──▶ BT chip (Telink TC32) ──UART, same bytes──▶ main MCU
      ◀─mesh 0x0211F1───                     ◀──UART──────────────
      ──GATT FFF0/FFF2/FFF3─▶ (side channel, §9)
```

The 8-byte V2 frame with its CRC8 ([../apk/commands.md](../apk/commands.md#frame-builders)) is the
UART protocol between the two chips, carried unchanged in the mesh vendor
model. The BT chip compiles in the same CRC8 table as the app (file `0x21bc4`:
`00 5e bc e2 61 3f dd 83 …`, reflected polynomial `0x8C`). The chip uses that
table only to **check frames arriving from the MCU** (§6) and to **stamp frames
it builds itself**. It never checks a frame arriving from the phone (§3).

The chip terminates two phone commands (`FD`, `FC`) and forwards everything
else. On the UART side it caches status records, bridges some MCU frames back
into the mesh, and acts on a few MCU control frames.

## 2. Mesh models

### Composition data (file `0x24308`, `.data` initial image)

```
CID 0x0211  PID 0x0001  VID 0x0141  CRPL 0x0069  Features 0x0007
Element 0: SIG 0000 0002 0003 1402 1400 1000 1002 1004 1006 1007 1300 1301 1303 1304
           Vendor 0x0211:0x0000
Element 1: SIG 1002 1306
```

The first 58 bytes are byte-identical in all three images. The SIG model IDs are
Config Server; Health Server and Client; Firmware Update Server (`0x1402`);
BLOB Transfer Server (`0x1400`); Generic OnOff, Level, Default Transition
Time, Power OnOff and Setup; Light Lightness and Setup; Light CTL and Setup;
and, on element 1, Generic Level and Light CTL Temperature.

The RAM copy is at `0x843744` (`0x843300 + (0x24308 − 0x23ec4)`). Four
literal-pool words hold that address (`0xff88`, `0x10184`, `0x10ab0`,
`0x11028`), and every use of them is a read:

- the model-ID walks at `0xfef6`–`0xff6e` and `0x1002a`–`0x1009c`, including
  the helpers they call (`0xfe0c` and `0xfe78` only load through the
  pointer);
- the halfword reads at `0x10a40`–`0x10a92`;
- the source of the copy at `0x11010`–`0x11014`.

None of them stores through the address.

### Vendor opcode table (`0x23764`, 16 rows of 20 bytes)

Each row is `op u16, flag u16, model u32, model u32, callback u32,
rsp_op u32`. The layout is read off the lookup at `0x148c4`, reached from
`0xa8aa` for opcodes whose top two bits are set (`0xa89c`–`0xa8a2`). It:

- walks the 16 rows with stride 20 and stops at `+320`
  (`0x148e6`–`0x148f0`, pool `0x14988` = `0x23764`);
- matches `+0` against the opcode (`0x148fe`);
- returns `+12` as the callback (`0x14902`–`0x14916`), `+16` as the response
  op (`0x14918`–`0x1492c`) and `+2 ≠ 0` as a flag (`0x14934`–`0x14942`);
- returns `+4` or `+8` as the model, depending on its third argument
  (`0x14944`–`0x14976`).

The receive path passes 0 (`0xd184` → `0xcf3c` → `0xcf5a`) and so gets `+8`,
the "rx model" below. The transmit paths pass 1 (`0xe2dc`, `0x10330`,
`0x10e1c`) and get `+4`.

| Row | Op | rx model | Callback | Response op |
|---|---|---|---|---|
| `0x2387c` | `F0` | `0x00000211` (vendor model 0, in composition) | `0x2ea1` → code `0x2ea0` | `F1` |
| `0x23890` | `F1` | `0x00010211` (not in composition) | `0x2e9d` → `0x2e9c` (`tmov r0,#0; tjex lr`) | — |
| `0x23764`–`0x23868` | `C0`–`CD` | Telink fast-provisioning / demo set | `0x146cd`, `0x14739`, `0x9da9`, `0x9e65`, `0x9f05`, `0xa021`, `0xa071`, `0xa0e9`, `0xa135`, `0xa139` | various |

The callback words are at `0x23888` (`F0`) and `0x2389c` (`F1`).

## 3. Vendor receive path (`0x2ea0`)

`0x2ea0(msg, len, ctx)` rejects `len > 200` (`0x2eac`), copies the frame to the
stack (`0x2ebc`, memcpy `0x15ce4`) and dispatches on `frame[0]`:

```
002ec0  tloadrb r3, [r7, #0]
002ec2  tcmp r3, #253      ; FD -> 0x2f34, answered locally
002ec6  tcmp r3, #252      ; FC -> 0x2f92, remember requester, then forward
002ed4  tjl 0x0e548        ; everything else: enqueue to the MCU unchanged
```

**No CRC check.** Nothing between `0x2ea0` and `0x2ec8` reads `frame[7]` or
touches the CRC table. A phone frame with a wrong CRC is forwarded exactly as
it arrived, and whether it is rejected is up to the MCU.

### Forwarding, and the one retry to the MCU

After the enqueue, the chip fills a pending-request block at `0x84b03c` (pool
load at `0x2ed8`):

| Offset | Written at | Value |
|---|---|---|
| `+0` | `0x2edc` | `1`, the retries remaining |
| `+1` | `0x2f06` / `0x2fac` / `0x2fba` | timeout: `len + 30`. When the configured UART baud (bytes `0x84b014+13..+16`) is 115 200 it is `0x29d4(len, 12) + 31` (`0x2fa2`–`0x2fac`), and at 250 000 it is `0x29d4(len, 26) + 31` (`0x2fb0`–`0x2fba`). The compares are at `0x2ef4`–`0x2f00`, against `0x3d090` and `225<<9`. `0x29d4` writes its two arguments to `0x800664` and `0x800668` and writes mode 1 to `0x800660`. It waits for `0x800660` to read zero and returns the word at `0x800664` (`0x29d4`, `0x29e0`–`0x2a0e`, pool `0x2a10`); the sibling entry `0x29d8` returns `0x80066c` instead, with interrupts masked around the access. Its callers use it as an unsigned quotient: `(n − 1)/d + 1` at `0x52da`–`0x52e2`, `(x + 9)/10` at `0x1025a`. So the timeout is `len/12 + 31` at 115 200 and `len/26 + 31` at 250 000 |
| `+2` | `0x2ee0` | `0`, the "MCU acknowledged" flag |
| `+3` | `0x2ee6` | frame length |
| `+4..` | `0x2f2c` | copy of the frame |
| `+259..+262` | `0x2f14`–`0x2f24` | timestamp from the system timer `0x800740`, OR 1: its low byte at `+0x103` (`0x2f14`), the next three bytes into the word at `+260`, whose top byte is kept (`0x2f16`–`0x2f24`). The poller reads it through the pool word `0x103` at `0x3b48` |

`0x3d090` and `0x1c200` are baud rates: `B0 A4` writes the same field (§6).

The main-loop poller at `0x3864` handles the block. When `+0` is non-zero and
more than `+1` × 16 000 ticks have passed (`0x3886`–`0x3896`), it decrements
`+0` and restamps the block. If
`+2` is still zero it then **enqueues the saved frame to the MCU again**
(`0x39ea`–`0x39f0`). Each forwarded phone frame is therefore sent to the MCU
at most twice. An MCU `B0 A5` frame sets `+2` (`0x3242`) and suppresses the
second send. None of this sends anything to the phone.

### FC (`0x2f92`)

```
002f92  r3 = 0x843390          ; pool 0x30d0
002f96  strb 0xAC -> [r3,#4]   ; "an AC answer is expected"
002f9a  strh ctx[+18] -> [r3,#2]
002f9e  strh ctx[+20] -> [r3,#0]
002fa0  tj 0x2eca              ; then the normal forward path
```

The two halfwords are the request's addressing from the mesh callback context.
The access-layer receive routine `0xd118` builds that context:

- it reads bytes 5–6 of the received network header into `r9` and bytes 7–8
  into `r7` (`0xd12c`–`0xd13c`). These are the SRC and DST positions of a
  Mesh network PDU;
- it stores them at `ctx+18` (`0xd1e0`/`0xd208`) and `ctx+20`
  (`0xd1e2`/`0xd20e`), then passes `ctx` to `0xe41c` (`0xd24a`), which
  calls the looked-up model callback with it (`0xe452`);
- it tests the bytes-7–8 value as a unicast or subscription target
  (`0xd29c`–`0xd2b4`) and the bytes-5–6 value against the node's own
  element range (`0xd2be`).

So `ctx+18` is the requester's source address and `ctx+20` is the address
the request was sent to. The FC frame itself goes to the MCU unchanged.

## 4. FD, answered locally (`0x2f34`)

FD is never forwarded. The handler branches on `frame[1]`:

| `frame[1]` | Target | Reply |
|---|---|---|
| `01` | `0x2fbe` | a status record, selected by `frame[6]` (§4.1) |
| `02` | `0x3016` | BLE version: `AF 20 00 00 66 FF FF 4C` |
| `03` | `0x2f44` | MCU version block (§4.3) |
| anything else, `04` included | `0x2f3e`–`0x2f42` | nothing. `r0 = 0` and a return, with no reply and no forward |

Every reply is assembled in the buffer at `0x843390` (length byte at `+5`,
data from `+6`). The CRC is computed over the data with the table at `0x21bc4`,
and the result goes out once through `0x2e60` with argument `0x83` (`0x2f8a`,
`0x300e`). `0x2e60` looks up the model (`0x14878`) and makes a single send
call. It has no loop, no timer and no ack wait.

### 4.1 FD 01, record read (`0x2fbe`)

`frame[6]`, the end byte of the V2 frame, selects the source. Each record
stores a length byte followed by the frame. The common copy at `0x305e`
copies `length` bytes into the reply buffer. The code at `0x2fdc` then
recomputes the CRC over the first `length − 1` bytes and overwrites the last
byte with it.

| `frame[6]` | Load at | Record | Boot value (length, then frame) |
|---|---|---|---|
| `A0` | `0x3098` | `0x8435fc` | `08 a0 0a 1b 32 ff ff 01 f9` |
| `A1` | `0x308c` | `0x843378` | `08 a1 0a 22 01 45 ff 01 a5` |
| `A2` | `0x30bc` | `0x843360` | `08 a2 0a bd fb e7 4f 01 eb` |
| `A3` | `0x3078` | `0x843384` | `08 a3 0a 02 00 ff ff 01 7e` |
| `A4` | `0x309c` | `0x843608` | `08 a4 0a 01 00 14 14 01 d3` |
| `A5` | `0x30b4` | `0x84336c` | `08 a5 00 ff ff ff ff ff ff` |
| `A6` | `0x305c` | `0x843338` | `08 a6 01 00 00 64 ff ff ff` |
| `A7` | `0x30b8` | `0x843460` | `0d a7 0d 64 09 00 0a 00 00 01 00 ff 64 00` |
| `A8` | `0x3090` | `0x843300` | `0b a8 0b 64 09 01 00 00 01 ff ff 00` |
| `A9` | `0x3094` | `0x84331c` | `0c a9 0c 64 09 00 85 85 85 00 00 00 00` |
| `AA` | `0x3088` | `0x843344` | `09 aa 09 64 09 01 00 02 ee 00` |
| `03` | `0x30a0` | `0x84352c` "last MCU frame" (length at `+5`, data at `+6`) | length 8, `a0 0a 1b 32 ff ff 01 f9` |
| any other value | `0x2fd8` | the reply buffer `0x843390` as it stands | length 8, `a0 0a 1b 32 ff ff 01 f9` |

The records are not all 8 bytes: `A7`–`AA` are 13, 11, 12 and 9 bytes. The
boot values are `.data` initial contents, not reads from flash (RAM address
`a` is file offset `0x23ec4 + (a − 0x843300)`). Their last byte is the CRC
slot: `A0`–`A4` carry a precomputed CRC, while `A7`–`AA` hold `00` there, which
`0x2fdc` overwrites with the real CRC when the record is sent.

**End byte `03`** returns the last-MCU-frame buffer. Every record handler
writes that buffer (§6), so `FD 01 … 03` returns whichever of `A0`–`AA` the
MCU sent most recently.

**Any other end byte**, `FF` for example, takes the default path at `0x2fd8`.
That path re-sends whatever the reply buffer `0x843390` already holds, with a
fresh CRC. At boot the buffer holds the `A0` default; afterwards it holds the
previous FD reply of any kind, whether record, `AF 20` or `AF 30`. A padded
request therefore returns stale or unrelated data. It does not read the `A0`
record.

### 4.2 FD 02, BLE version (`0x3016`)

The reply is `AF 20 00 00`, then `tmov r3,#0x66` at `0x3026` for the version,
then `FF FF` at `0x302a`–`0x302e`. The CRC is `0x4C`. The version is an
immediate compiled into the image and does not depend on the MCU.

### 4.3 FD 03, MCU version (`0x2f44`), and the block at `0x84b15c`

The reply is built at `0x2f44`–`0x2f8a`:

```
[6]=AF  [7]=30  [8]=hi(blk+4)  [9]=lo(blk+4)  [10]=blk+6  [11]=FF  [12]=FF  [13]=CRC
```

`blk` is the 8-byte block at `0x84b15c`, which is in BSS. The pool load is at
`0x2f4e`.

**Boot** (`0x2c94`, called from `0x36e2`). `0x2c98` zeroes the block, and
`0x2ca0`–`0x2ca6` clears the pending block (`0x107` bytes at `0x84b03c`).
`0x2cb4` reads 8 bytes from flash `0x78000` (`0xF0 << 11`). If halfword 0 is
`0x5cc5` (pool `0x2cdc`), those bytes are copied in. Otherwise the ROM default
at file `0x21b9c` is copied: `c5 5c 01 00 00 00 00 ff`.

**Runtime writers.** Only two literal loads of `0x84b15c` store to it:

| Where | Field | Source |
|---|---|---|
| UART `AD` handler `0x31f2` (§6) | `+2` ← `frame[1]<<8 \| frame[2]`, `+4` ← `frame[3]<<8 \| frame[4]`, `+6` ← `frame[5]` | the MCU |
| UART `B0 A4` handler, `0x3404` | `+7` ← the baud selector (§6) | the MCU |

The other literal loads only read it: `0x2dbe`, where the advert builder reads
`+2`, and `0x2f4e`.

**Flash.** Nothing in this image writes flash `0x78000`. The immediate
`0xF0<<11` appears once (`0x2cac`), no literal word `0x00078000` exists in
the code region, and `0x5cc5` is referenced only at `0x2cdc`. A value in flash
`0x78000` is therefore not written by this image. Whether a given light has
one is open ([§12](#12-open-questions)).

With the ROM default, a light whose MCU has sent no `AD` frame answers
**`AF 30 00 00 00 FF FF 63`**. The `blk+2` field is not in the FD 03 reply. It
goes into the advert (§8).

## 5. What writes the status records

For each of the eleven records there are exactly two literal loads: the FD 01
reader in §4.1 and the UART record handler in §6. `0x843300` (`A8`) also has
the crt0 `.data` loads at `0x0138`/`0x0160`. For example:

- `A0` `0x8435fc`: read at `0x3098`, written at `0x3180`.
- `A3` `0x843384`: read at `0x3078`, written at `0x31b0`.

**The BT chip never writes a phone command into a record.** The vendor
receive path writes only the pending block and the FC requester fields. The
`B0` handler (§6) acknowledges and acts, but it never writes a record. A record
changes only when the MCU sends a UART frame whose first byte is that record's
sub-command. What the MCU sends, and when, is MCU behaviour. See
[../live/](../live/) for observed record contents.

## 6. The UART link

- **To the MCU.** `0x0e548(buf, len, 0, 0)` pushes onto the TX ring at
  `0x8436b8` (`0x15e34`). There is no extra link framing: the bytes enqueued
  are the V2/V3 frame itself.
- **UART init.** `0x0e56c(baud)` calls `0x176ac(0x102, 0x101)` (`0x0e596`)
  and `0x173d8(baud, 32 000 000, 0, 0)` (`0x0e5b8`, pool `0x0e600` =
  `0x01e84800`). At boot it is called from `0x4094` with
  `baud = 150<<6 = 9600`. No literal load of `0x84b15c` reads `+7`, where
  `B0 A4` stores its selector. The reads are `+2` (`0x2dc0`, `0x3206`), `+4`
  and `+6` (`0x2f50`/`0x2f58`, `0x3274`/`0x327a`), and the boot baud does
  not depend on `+7`.
- **From the MCU.** The DMA receive loop calls `0x310c(buf+4, len)` at
  `0x0e63a`.

### Receive handler (`0x310c`)

1. **CRC check** (`0x3116`–`0x3140`): CRC8 over `frame[0 .. len−2]`, compared
   with `frame[len−1]`.
2. **On a mismatch** (`0x3142`), the raw bytes go to `0x1c31c(0x30, frame,
   len)`, a GATT notify on ATT handle `0x30`, which is the `FFF3` value (§9).
   A frame starting `BB` reaches the phone only this way. With a valid CRC
   its index is `0x1B`, whose table entry is the drop `0x314c`. For example
   CRC8(`BB 40`) is `0x67`, so a 3-byte `BB 40 55` fails the check and is
   notified on `FFF3`.
3. **On a match**, index = `(frame[0] + 0x60) & 0xFF`. Values above `0x3F` are
   dropped (`0x3156`). Otherwise the handler jumps through the 64-word table at
   `0x21a94` (pool `0x3460`), which covers sub-commands `A0`–`DF`.

### The complete table (`0x21a94`)

| Sub | Handler | Action |
|---|---|---|
| `A0` | `0x3180` | record `0x8435fc`, then the shared tail below |
| `A1` | `0x31a8` | record `0x843378`, then `tj 0x3182` |
| `A2` | `0x31ac` | record `0x843360` |
| `A3` | `0x31b0` | record `0x843384` |
| `A4` | `0x31b4` | record `0x843608` |
| `A5` | `0x31b8` | record `0x84336c` |
| `A6` | `0x31bc` | record `0x843338` |
| `A7` | `0x31c0` | record `0x843460` |
| `A8` | `0x31c4` | record `0x843300` |
| `A9` | `0x31c8` | record `0x84331c` |
| `AA` | `0x31cc` | record `0x843344` |
| `AB` | `0x314c` | drop |
| `AC` | `0x31d0` | return to the FC requester |
| `AD` | `0x31f2` | update the MCU version block |
| `AE`, `AF` | `0x314c` | drop |
| `B0` | `0x3228` | MCU control, sub-dispatched on `frame[1]` |
| `B1`–`C0` | `0x314c` | drop |
| `C1` | `0x324a` | send a vendor `F0` command into the mesh |
| `C2`–`DE` | `0x314c` | drop |
| `DF` | `0x3162` | forward to the mesh on `F1` |

The table is the same in all three images, with its entries shifted (§10).

**Record tail (`0x3182`–`0x31a6`).** Every `A0`–`AA` stub loads its record
address into `r0` and joins this tail, which:

1. stores `len` at `record+0` and copies the frame to `record+1`;
2. stores `len` at `0x84352c+5` and copies the frame to `0x84352c+6`, the
   last-MCU-frame buffer;
3. sets `0x84b028+17 = 1` and `0x84b028+1 = 3` (`0x319c`–`0x31a4`).

**The flags' reader, the main-loop poller at `0x38b6`** (pool `0x3b4c`).
Five literal loads of `0x84b028` exist: this tail, the `AD` handler
(`0x321c`), init (`0x36e6`), the `B0 A4` timer callback `0x2bf8`
(`0x2c4a`, which clears `+0`, `+1` and `+15`) and the poller. The poller
does the following:

- **While `+15` is 0** (`0x38b8`). Each time more than 1 600 000 ticks
  (pool `0x3b50`) have passed since the stamp at `+11..+14`, it restamps and
  enqueues `FD 00 FF FF FF FF FF 38` to the MCU from `0x84b028+2`
  (`0x38d2`–`0x3936`). **This is a baud probe.** `0x84b028+16` counts the
  polls; after 40 (`0x3a06`) it sets `+10`, and from then on every second
  poll advances the baud index `0x84b014+1` 0 → 1 → 2 → 0
  (`0x3a8c`–`0x3aa4`, `0x3b0e`): 0 is 9600 (`150<<14`, `0x3aa6`–`0x3aa8`),
  1 is 115 200 (`225<<17`, `0x3c04`), 2 is 250 000 (pool `0x3b74` =
  `0x3d09000`). While `0x84b014+0` is 0 — only the MCU's `B0 A2` sets it
  (`0x3ab2`) — each step stores the baud into `0x84b014+13..+16` and re-inits
  the UART with `0x173d8(baud, 32 000 000)` (`0x3aca`), `0x175a0(1, 1)` and
  `0x1b004`, and the next `FD 00` goes out at the new rate.
- **Once `+15` is non-zero** (set by `AD`, `0x321e`) **and while `+17` is 0**
  (`0x3950`). Each time more than 8 000 000 ticks (pool `0x3b5c`) have
  passed, it increments `+1` and enqueues `FD 01 FF FF FF FF 03 D8`
  (`0x3990`–`0x39c4`, sent through `0x392c`–`0x3936`). With `+1` at 3 before
  the increment (`0x397e`–`0x3988`, `0x3a10`) it first steps the baud index
  down one (2 → 1, 1 → 0, 0 → 2, `0x3b7c`) and re-inits the UART (`0x3ba8`)
  without the `B0 A2` check; at 6 it steps it back up (`0x3a1a`–`0x3a4c`) and
  that poll sends nothing. When `+1` is above 9 it sets `+17 = 1`
  (`0x398a` → `0x3b38`). So `FD 01 … 03` goes out nine times (with `+1` = 1–6
  and 8–10), the fourth to sixth at the neighbouring baud.
- **Nothing keeps the probed baud**: no code reads `0x84b15c+7` and nothing
  writes flash, so every chip boot starts again at 9600. LK8720 (`0x3abe`,
  `0x3b82`, `0x3c60`, re-init `0x17504`) and LK8728B (`0x3a2e`, `0x3af2`,
  `0x3bd0`, re-init `0x1749c`) have the same probe.
- **Stopping.** The only stores to `+17` are that one and the record tail,
  and both store 1. So the first record frame from the MCU ends the
  `FD 01 … 03` polling for good.

**`AC` (`0x31d0`).** The handler requires the state predicate `0x5c6c`, which
returns `0x5c30() == 2`. `0x5c30` reads the bytes `0x84b5d0+10` and `+11`
(pool `0x5c64`) and the byte `0x84b634+66` (pool `0x5c68`). The predicate is
therefore true exactly when `+10` is 38, or `+11` is 38, or both are 0 and `0x84b634+66` is 2 (`0x5c30`–`0x5c60`). The value 38 is stored to `+11` at `0x5bc0`, `0x5c06` and `0x66b0` and to `+10` at `0x6882`. `0x84b634+66` is set to 2 at `0x12248`, right after `0x12218` copies 25 bytes of a received message to `0x84b634+68`, whose bytes 23–24 must pass the unicast test `0x1cd84` (`0x121f8`); it is cleared at `0x9a20`, on the `B0 A0` erase path. Only if `0x843390+4 == 0xAC`, the marker
set by FC, does it clear the marker and call `0x2e08(frame, len, [+0], [+2])`.
That sends the frame on vendor op `F1` (`0x2e22`, `tmov r0,#241`), addressed
with the requester fields saved at §3. An `AC` that arrives with no pending FC
is dropped. The saved requester is single-slot, so a second FC before the
answer overwrites the first.

**`AD` (`0x31f2`).** The handler parses `frame[1..2]` and `frame[3..4]` big-endian
and takes `frame[5]`. It compares them with `blk+2`, `+4` and `+6`
(`0x3206`, `0x3274`–`0x327e`). If any differs, it stores all three
(`0x320c`–`0x3210`) and, if the new `+2` value is non-zero, calls `0x2d94`.
`0x2d94` is the **advert builder** (§8), not a persistence routine: it never
writes flash. Whether or not anything changed, it then sets `0x84b028+15 = 1`
and calls `0x191dc(1)`.

**`DF` (`0x3162`).** Behind the same state predicate, the handler clears the
FC marker (`0x316e`), so a pending FC answer is lost. It then calls
`0x2e08(frame, len, [0x84ac3e], 0xFEF0)` (pool words `0x3468`, `0x346c`).
`0x2e08(frame, len, a, b)` calls `0x10e3c(0xF1, frame, len, a, b, 0, 0)`
(`0x2e1a`–`0x2e2a`), so `DF` and `AC` put their addresses in the same two
slots. In `0x10e3c` the second slot, `b`, is the destination:

- `0x10dec` (`0x10e64`) tests `b` against the range
  `[0x84ac3e] .. [0x84ac3e] + [0x8436ee]` (pools `0x10e34`, `0x10e38`);
- `0xe154` stores `b` at `+10` of the transmit record (`0xe212`–`0xe21a`) and
  tests it with `0x10d74` (the same range, `0xe24e`), `0x1cd84` (unicast,
  below `0x8000`, `0xe258`) and `0x1cd90` (virtual,
  `(b & 0xC000) == 0x8000`, `0xe2a2`). Only a destination can be a virtual
  address.

The receive side applies the same range test to a frame's source field
(`0xd2be`), and `0xd02c` turns an address in that range into
`address − [0x84ac3e]`. `0x84ac3e` is therefore the node's primary element
address, and `[0x8436ee]` is the element count, which boots as 2 (file
`0x242b2`), matching the two elements in the composition. 34 literal-pool
words in the code region hold `0x84ac3e`. `DF` therefore sends from the
primary element to `0xFEF0`. That value is neither unicast nor virtual, and
it lies in the Mesh group range `0xC000`–`0xFEFF`.

**Who receives `0xFEF0`.** The Proxy Configuration handler `0x715c` adds
`0xFEF0` to the chip's own proxy filter after every Add Addresses message
(opcode 1): `0x6ff4(0, 0xFEF0)` at `0x71fe`–`0x7202`, pool `0x7254`;
Set Filter Type (opcode 0) clears 16 entries and Remove (opcode 2,
`0x7208`–`0x7248`) does not add it. So the light a phone is connected to as a
proxy forwards `DF` reports to that phone as soon as the phone adds any
filter address; no node subscribes to the group. No MCU image references
`0xFEF0`.

**`C1` (`0x324a`).** Behind the predicate, the handler calls
`0x0e3b8(0xF0, frame+3, len−4, dst = frame[1] | frame[2]<<8)` at `0x326e`. It
sends a vendor `F0` command into the mesh on the MCU's behalf. The payload
excludes the header bytes and the trailing CRC.

### B0 sub-dispatch (`0x3228`, on `frame[1]`)

Each handled case sends an 8-byte `E0 <sub> … <crc>` frame back to the MCU
through `0x0e548`. `E0` is BT→MCU only.

| `B0 xx` | Handler | Reply to MCU | Other effect |
|---|---|---|---|
| `A0` | `0x3282` | `E0 A0 FF FF FF FF FF A7` | Arms the one-shot at `0x84b144` (`0x32b8`–`0x32dc`): flag 1, 500, timestamp. It expires after 500 × 16 000 ticks (`0x3854`–`0x3860`). The poller (`0x3836`, `0x39c6`–`0x39e4`, `0x3b24`) then calls `0x9980`, which erases the flash sectors `0x30000`–`0x3F000` (loop `0x99a0`–`0x99ae`) and `0x70000`–`0x75000` (`0x99b0`–`0x99dc`) through `0x165d0`, and then calls `0x07d4`. `0x07d4` calls the function pointer at `0x84cb54` with `(1, 0x40, [0x800740] + 64 000)` (`0x07de`–`0x07f8`, pool `0x0818`) and then branches to itself forever (`0x07fc`). That pointer is stored once, at boot: `0x1f79` (`0x2b0`, pool `0x2f8`), so the callee is `0x1f78(mode, wake, tick)`: bit `0x40` of `wake` gates arithmetic on `tick` (`0x1f9c`–`0x1fd6`), and mode `0x80` takes its own path (`0x2040`) |
| `A1` | `0x32e0` | `E0 A1 FF FF FF FF FF crc` | `0x17b28(19)`, then a software timer (`0x7e38`) with callback `0x2bd8` and interval 500 000 (pool `0x34b4`/`0x34b8`). `0x7e38` stores its interval × 16 in ticks (`0x7e5a`–`0x7e62`), so this is 8 000 000 ticks, the same as the `B0 A0` one-shot. `0x2bd8` calls the function pointer at `0x84cb54` with `(0x80, 0x10, 0)` (`0x2bda`–`0x2be4`, pool `0x2bf0`), the same call the `SLEEP` command makes (§9) |
| `A2` | `0x3326` | `E0 A2` + bytes `[1],[0],[2],[3],[4]` of `0x8438d0` + crc | Sets `0x84b014+0 = 1`, which the poller reads (`0x3ab2`). `0x8438d0` is the 6-byte value the advert carries at `[10..15]` |
| `A4` | `0x336e` | `E0 A4 <sel> <hi> <lo> FF FF crc` | See below |
| `A5` | `0x3242` | none | Sets `0x84b03c+2 = 1`, which suppresses the pending retry (§3) |
| other | `0x3240` | none | dropped |

**`B0 A4`, a UART baud change.** The handler:

1. is ignored while the `0x84b144` one-shot is armed (`0x336e`–`0x3376`);
2. takes `v = frame[3]<<8 | frame[4]` into `0x84b014+7/+8`, forcing it to 20
   unless it is in 20–1000 (`0x339a`–`0x33ac`);
3. selects a baud from `frame[2]` into bytes `0x84b014+13..+16`:
   - `0` or any other value: **9600** (`150<<14`, `0x33c4`, `0x3448`);
   - `1`: **250 000** (pool `0x34e0` = `0x03d09000`, `0x34c8`);
   - `2`: **115 200** (`225<<17`, `0x34d8`).

   The selector `<sel>` echoed in the reply is 0, 1 or 2; any other value is
   echoed as 0;
4. stores `<sel>` at `0x84b15c+7` (`0x3406`);
5. sends the `E0 A4` reply (`0x3426`);
6. arms a timer with callback `0x2bf8` after `1000·v` (`0x342a`–`0x343e`).
   `0x2bf8` reads the new baud back and calls `0x173d8(baud, 32 000 000)`
   (pool `0x2c78`), the same routine UART init uses at `0x0e5b8`. It also
   pokes `0x175a0` and `0x1b004`.

In short, the MCU asks for a baud change, the chip acknowledges at the old
rate, and it switches after `0x7e38` interval `1000·v`. `0x7e38` multiplies
its interval by 16 (`0x7e5a`), which gives 16 000·`v` ticks, from 320 000 to
16 000 000. The callback then clears `0x84b028+0`, `+1` and `+15`
(`0x2c4a`–`0x2c52`), which restarts the `FD 00` polling (§6, the flags'
reader). The baud field also sizes the retry timeout in §3.

## 7. Timers and retries, in summary

- **Replies to the phone** (`0x2e60`, `0x2e08`) are sent once, and the chip
  never waits for an ack from the phone.
- **A forwarded phone frame** gets one resend to the MCU after
  `(len + 30)` × 16 000 ticks (at a baud other than 115 200 and 250 000),
  unless the MCU sends `B0 A5` first (§3).
- **`B0` retries** belong to the MCU: the chip answers each `B0` with one `E0`.
  Whether the MCU resends `B0` until it sees `E0` is MCU behaviour: in the
  published MCU images it does (TP2R sends `B0 A2` until the address is
  known, SL RF every third pass until `E0 A2`, the OP lights two or three tries per
  message, EC7B until `E0 A2`; [C1](mcu/c1.md), [C4](mcu/c4.md),
  [C5](mcu/c5.md), [C6](mcu/c6.md)).
- **The baud probe** (§6) re-inits the UART every second `FD 00` poll after
  the fortieth until the MCU sends `B0 A2`, and twice during the `FD 01`
  polls.
- **The one-shot at `0x84b144`** is armed by `B0 A0` (500), by `DVRESET` (100,
  via `0x2d40` at `0x3d42`) and by a path at `0x36a4`. When it expires, the
  poller at `0x3836` ends in `0x07d4`, which does not return (§6, `B0 A0`).

## 8. Advertising (`0x2d94`)

`0x2d94` copies a 31-byte template from `0x21ba4` (`07 09 "GD_LED"`, then
`16 ff` manufacturer data) and fills it in. It passes the result to
`0x19308(buf, 31)` (`0x2dea`–`0x2dee`).

| Byte | Value | Source |
|---|---|---|
| `[10..15]` | 6 bytes, the BLE address | `0x8438d0` (`0x2db6`) |
| `[16..17]` | `blk+2`, little-endian | `0x84b15c+2` (`0x2dbe`), written by UART `AD` |
| `[18..19]` | halfword | `0x84ac3e` (`0x2dc8`) |
| `[20]` | `01` | `0x2dd4` |
| `[21]` | `00` | |
| `[22..23]` | `FF FF` | |
| `[24]` | `66`, the BLE version | `0x2de2` |
| `[25..26]` | `00 00` | |
| `[27]` | `00`, the variant | `0x2de8` |

`0x2d94` is called at init (`0x3720`), from `0x40dc` and from the `AD`
handler (`0x3216`).

- **`0x8438d0` is the device address.** `0xdf24` reads 8 bytes from flash
  `[0x8437ac]` (`.data` boot value `0x76000`) through `0x16638`; unless they
  are blank (compared with the FF×6 at `0x23488`) they are copied into
  `0x8438d0` (`0xdf54`); otherwise the chip takes 3 random bytes (`0x15d74`)
  plus `38 C1 A4` and writes them to `0x76000` (`0x16654`). The same 6 bytes
  are copied into offset `+6` of the advertising PDU, the AdvA field
  (`0x4d78`, `0x12968`).
- **`0x19308(buf, n)` sets the advertising data**: it returns 18 for n > 31,
  copies the data to its buffer + 12, and sets the length byte at `+5` to
  n + 6 and the DMA length at `+0` to n + 8, the ADV PDU layout.

## 9. GATT and the FFF0 side channel

The attribute table is at `0x21d88`: 55 handles in 27-byte packed rows. It
holds GAP `1800`, GATT `1801` (`2A05`), Device Information `180A` (PnP ID
`02 8a24 6682 0100` at `0x22370`; firmware revision `"01004101,4101"` plus a
version byte at `0x235bc`), Mesh Provisioning `1827` and Mesh Proxy `1828`.
The remaining services are:

| Service | Characteristics |
|---|---|
| Telink OTA `00010203-0405-0607-0809-0a0b0c0d1912` (bytes at `0x21d64`) | `…2b12` "OTA", handle `0x0f`, write `0x77a5`, read `0x7615` |
| `…7fde` (bytes at `0x22388`) | `…7fdf` "USER", handle `0x25` |
| **`FFF0`** (RAM UUIDs `0x843614..0x84361e`) | **`FFF1`** "CMD RSP", notify, value handle `0x29` |
| | **`FFF2`** "CMD", write, handle `0x2d`, callback `0x3c85` |
| | **`FFF3`** "MCU OTA", write and notify, handle `0x30`, 200-byte value `0x84b170`, callback `0x3e4d` |

**Telink OTA gate.** The OTA write callback `0x77a4` calls `0x0d954`, which
reads the byte at `0x848804`, and discards the write when it is zero
(`0x77b4`–`0x77ba`). The byte is set to 1 at `0x71a8`, in the Proxy Data-In
parser, and cleared at `0x0db8c`. See [ota-login-gate.md](flashing/ota-login-gate.md).

### FFF2, factory commands (`0x3c84`)

The handler takes the value length as `(pkt[6] − 3) & 0xFF`
(`0x3c8c`–`0x3c96`) and accepts lengths from 1 to 254 (`0x3c98`–`0x3ca2`).
The value is copied
from `pkt+13` and compared by prefix with `0x15c6c`. Replies are notified on
handle `0x29` (`FFF1`).

| Match | Strings | Effect |
|---|---|---|
| `DVRESET`, 7 bytes, `0x3cd4` | `0x21cd0` → `"DVRESET:OK"` `0x21cd8` | Notifies `DVRESET:OK`. Sends `E0 A4 00 00 64 FF FF B0` to the MCU (`0x34e4`). Arms the 100 ms one-shot with flag 1 (`0x2d40(100,1)`), which erases the flash sectors and reboots as for `B0 A0` (§6). |
| `SLEEP`, 5, `0x3ce2` | `0x21ce4` → `"SLEEP:OK"` `0x21cec` | Notifies, calls `0x17b28(19)`, then `[0x84cb54](0x80, 0x10, 0)` (pool `0x3e28`) |
| `SRCTEST`, 7, `0x3cf0` | `0x21cf8` | Echoes the written bytes on `FFF1` (`0x3d18`) |
| `SWSON`, exactly 5 bytes, `0x3d70` | `0x21d00` → `"SWSON:OK"` `0x21d08` | GPIO setup on pin `0x80`, then notifies |
| 130 bytes with `[0] == 4` | — | Block assembler at `0x3dc6` into `0x84b238`: `[1]` is the block index 0–3, and 128 bytes land at `+3 + 128·idx`. On block 3, if four blocks arrived, it sends `5A` + 512 bytes (length `0x201`) to the MCU; otherwise it clears the buffer. |
| anything else | — | Forwarded to the MCU unchanged (`0x3d0a`) |

`0x201` is the enqueue length: 513 bytes.

### FFF3, raw pipe to the MCU (`0x3e4c`)

The handler applies the same length rule. It calls `0x191dc(0)`, enqueues the
value to the MCU (`0x3e78`), then calls `0x191dc(1)`. The chip does not parse
the value. MCU replies come back through the CRC-fail notify path in §6.

## 10. LK8720 and LK8728B

Most differences are relocation. The vendor protocol logic is the same apart
from the items below, which were checked in each image.

### Anchors

| Anchor | LK8620 | LK8720 | LK8728B |
|---|---|---|---|
| Vendor rx | `0x2ea0` | `0x2f00` | `0x2ea0` |
| FD / FC compare | `0x2ec2` / `0x2ec6` | `0x2f2c` / `0x2f30` | `0x2ec2` / `0x2ec6` |
| UART enqueue | `0x0e548` | `0x0e618` | `0x0e5d0` |
| FD sub-dispatch (frame register) | `0x2f34` (`r7`) | `0x2f9e` (`r2`, set by `tmov r2,sp` at `0x2f28`) | `0x2f34` (`r7`) |
| FD 02 version immediate | `0x3026` (`0x66`) | `0x30d4` (`0x66`) | `0x3026` (`0x67`) |
| FD 03 | `0x2f44` | `0x3010` | `0x2f44` |
| UART rx / table | `0x310c` / `0x21a94` | `0x31c0` / `0x21bb4` | `0x3110` / `0x21b54` |
| Table default (drop) | `0x314c` | `0x3200` | `0x3150` |
| CRC8 table | `0x21bc4` | `0x21ce4` | `0x21c84` |
| Composition | `0x24308` | `0x24424` | `0x243c4` |

The UART tables have the same 16 live entries in all three images. In LK8720
they are shifted by +`0xb4`: `A0 0x3234`, `AC 0x3284`, `AD 0x32a6`,
`B0 0x32dc`, `C1 0x32fe`, `DF 0x3216`. In LK8728B they are shifted by +4:
`A0 0x3184`, `AC 0x31d4`, `AD 0x31f6`, `B0 0x322c`, `C1 0x324e`,
`DF 0x3166`.

### The variant byte

Header byte `0x21` is the module variant: 0, 1 and 3 in the three images.
Bytes `0x22..0x23` hold the BLE version, big-endian. The variant also appears
in the following places:

| | LK8620 | LK8720 | LK8728B |
|---|---|---|---|
| FD 02 `[11]` | `FF` (`0x302a`) | `1` (`r5`, set at `0x2f0e`, stored at `0x30d8`) | `3` (`0x302a`) |
| FD 02 reply | `AF 20 00 00 66 FF FF 4C` | `AF 20 00 00 66 01 FF 09` | `AF 20 00 00 67 03 FF 33` |
| Advert `[24]` / `[27]` | `66` / `0` | `66` / `1` (`0x2e32`, `0x2e48`) | `67` / `3` (`0x2de0`, `0x2de8`) |

### FD 04 on LK8720 only

On LK8720, `0x2fb0` compares `frame[1]` with 4 and, if they match, builds
`AF 40 FF FF FF FF FF 0B` (`0x2fb4`–`0x2fe8`). It then sets the byte at
`0x843c58` to 1 (`0x2fea`–`0x2fee`, pool `0x3188`). That byte is cleared on
disconnect at `0x3f86` and checked in the Telink OTA write callback at
`0x78c8`: if it is zero, the callback calls `ota_set_result(7)` (`0x780c`,
`r0 = 7`) and returns. The OTA start packet (index `0xFF00`) and ordinary data
packets both reach that check. So do the two other command indices, compared
at `0x788c`/`0x7892` (pool `0x7af8` = `0xFF01`, `0x7afc` = `0xFF02`). `0xFF01`
goes `0x7960` → `0x798c`/`0x79a4` → `0x78c8`, and `0xFF02` goes `0x79a6` →
`0x79d4` → `0x78c8`. `0x780c(r)` stores `r` and notifies the phone with a
4-byte `06 FF r …` packet through `0x1c448` (`0x7828`–`0x784c`). The only
store of 1 to `0x843c58` is the `FD 04` handler: its literal loads are
`0x2fec` (set), `0x3f88` (clear) and `0x78c8` (read). On LK8720, therefore,
each of these packet paths ends in `0x780c(7)` unless `FD 04` came earlier on
the same connection.

**What result 7 then does (LK8720).** `0x780c` records a result only once per
transfer, and only after the start command:

- it returns without recording unless the byte at `0x84b8fc` is non-zero
  (`0x7814`–`0x781a`). Of its three literal loads, the only store is in the
  `0xFF01` (start) branch, which sets it to 1 (`0x796a`–`0x796c`) before
  joining `0x78c8`, so the start command itself records result 7. The third
  load, at `0x1b442`, calls the OTA poller (through `0x7c78`) while it is
  non-zero;
- it also returns if the word at `0x8483dc` is already non-zero
  (`0x781c`–`0x7822`). Otherwise it stores the result at `0x8483f9`
  (`0x7828`–`0x782a`), stamps `0x8483dc` from the system timer OR 1
  (`0x782c`–`0x7834`) and sends the `06 FF r` notification. Later calls,
  including ones for good data packets, change nothing.

The OTA poller `0x7bd0` returns while `0x8483dc` is zero (`0x7bd2`–`0x7bd8`)
and, once its timer checks pass, calls `0x7b3c` with the stored result
(`0x7c04`–`0x7c08`). With a non-zero result, `0x7b3c` erases the area the
data packets were written to, in steps of 256 packets, through `0x166fc`
(`0x7b56`–`0x7b6a`), and does not call `0x7658`. `0x166fc` is the same routine
as LK8620's flash erase `0x165d0`. With result 0 it calls `0x7658` instead,
which writes `4B`, the first byte of the `KNLT` magic, at `+8` of the new image
area (`0x7674`–`0x7682`) and zeroes the same four bytes of the other area
(`0x7686`–`0x769c`). Data packets are still written and read back
(`0x7a1e`–`0x7a46`) while result 7 stands; they are erased afterwards. So on
LK8720 a Telink OTA without `FD 04` on the same connection never marks the new
image and erases what it wrote.

LK8620 and LK8728B drop `FD 04` without replying (`0x2f3e`–`0x2f42` in both).

### Anti-cross-flash guard on LK8728B v67

- **GATT OTA.** On packet index 2 (`0x79aa`–`0x79ac` → `0x7a70`), the
  callback checks the saved state at `0x8482d8` (non-null test `0x359c`). If
  `[+2]` is above `0x140`, the image version `pkt[17]<<8 | pkt[18]` (image
  bytes `0x22..0x23`) is above `0x66`, and `pkt[16]` (image byte `0x21`, the
  variant) is not 3, it sets result 7 (`0x7aa2`). `[+2]` is saved from
  packet index 0 at `0x789e`–`0x78a6` as `pkt[19] | pkt[20]<<8`, which is
  image bytes 4–5 (`[+0]` gets bytes 2–3 at `0x7892`–`0x789c`). In all three
  images those bytes are `41 01`, the composition VID `0x0141`, which is
  above `0x140`.
- **Mesh DFU** metadata check `0x13220`. The same three tests at
  `0x13384`–`0x133a8` produce status 5 (`0x133ac`).

In both checks each test branches past the error on its own: GATT
`0x7a84`/`0x7a94`/`0x7a9a` → `0x7aa6` (result 0), DFU `0x13392` →
`0x133b2` and `0x133a2`/`0x133a8` → `0x133c2`. An image at version `0x66` or
lower therefore passes either check whatever its variant.

### Record `03` in all three images

The `FD 01` end-byte `03` branch and its last-frame buffer exist in each image,
with the same two references (the reader, and the pool word the record
handlers' copy uses):

| Image | Branch | Buffer | Pool words |
|---|---|---|---|
| LK8620 v66 | `0x2fd0` → `0x30a0` | `0x84352c` | `0x30fc`, `0x3474` |
| LK8720 v66 | `0x307e` → `0x314e` | `0x84362c` | `0x31b0`, `0x3528` |
| LK8728B v67 | `0x2fd0` → `0x30a2` | `0x84351c` | `0x3100`, `0x3478` |

### Board-level differences

These do not affect the protocol.

| | LK8620 | LK8720 | LK8728B |
|---|---|---|---|
| UART init (`0x0e56c` and equivalents), pin-select call | `0x176ac(0x102, 0x101)` at `0x0e596` | `0x177d8(0x204, 0x180)` at `0x0e668` | `0x17770(0x204, 0x180)` at `0x0e620` |
| Init, call right after the advert build (LK8620 `0x3720`) | `0x2938(0x38)` at `0x3724` | `0x2998(0xA9)` at `0x37d8` | `0x2934(0xA9)` at `0x374c` |
| Literal `0x00000999` in the code region | none | one, at `0x15d90`, stored by `0x15d3c` into `[0x84ae3c]` (`0x15d7a`–`0x15d7e`); `0x15d3c` is called at `0x37de` | none |

The three pin-select routines (`0x176ac`, `0x177d8`, `0x17770`) disassemble
to the same instruction sequence once addresses are ignored.

## 11. Corrections

### To earlier readings of this image

- **"The vendor receive handler validates the CRC8."** It does not (§3). The
  CRC is checked only on UART frames from the MCU (§6).
- **"Eleven 8-byte shadow records, initialised from flash defaults."** The
  records are length-prefixed, and `A7`–`AA` are longer than 8 bytes. Their
  boot values are `.data` initial contents copied by crt0, not flash reads.
- **"Records are written only by an inbound frame whose first byte is the
  record's sub."** This is correct. The corollary it drew, that nothing
  refreshes the cache, was an MCU-side assumption and is not firmware evidence
  here; see [../live/](../live/). The `B0` handler never writes a record.
- **"A padded (`FF`) end byte returns the flash default."** It returns the
  current contents of the reply buffer (§4.1), which equal the `A0` default
  only until the first FD reply.
- **Vendor op table rows at `0x23880`/`0x2388c`.** The rows are at `0x2387c`
  and `0x23890`, with the callback words at `0x23888` and `0x2389c`.
- **The "proof the MCU's live-state path is dead" section** has been dropped.
  It was reasoning about MCU behaviour, which is outside the scope of this
  document; for what lights did, see [../live/](../live/).
- **The patch design** is covered in [flashing/README.md](flashing/README.md).
  A patch detouring the FD handler must allow for LK8720 keeping the frame
  pointer in caller-saved `r2` (`0x2f28`), whereas LK8620 and LK8728B use
  `r7`.

### Corrections to an earlier audit

- **`B0 A4`** is a UART baud change (§6), not "live brightness/CCT pushed to
  the mesh" and not a sleep timer.
- **`B0 A1`** does not store `frame[13..14]`. It acks, then arms a 0.5 s timer
  that makes the same call as `SLEEP`.
- **`B0 A0`** does more than ack. It arms the reset one-shot at `0x84b144`.
- **`B0 A5`** does not "arm the poller". It suppresses the pending resend.
- **The pending block** stores the frame length at `+3`, not a TID. The values
  `0x3d090`/`0x1c200` are baud rates, not group addresses.
- **"The only retransmit loop is in the MCU."** The BT chip resends a
  forwarded phone frame to the MCU once (§3).
- **`AD` → `0x2d94`** rebuilds the advert. It does not persist anything, and
  nothing in the image writes flash `0x78000`.
- **`FD 01 … 03`** reads the last-MCU-frame buffer, not "a copy of the A0
  record".
- **`0x3d090`/`0x1c200` in the pending block** are baud rates, not group
  addresses (§3).
- **`DF`'s destination `0xFEF0`** is a group address the chip's own proxy
  filter holds (§6), not "the publish address".
- **`DF`** goes to `0xFEF0` with `0x84ac3e` in the other address slot (§6).
  The address is not read from model publication.
- **The FFF2 `0x0201`** is a length (513 bytes), not an opcode.
- **Composition data** has two elements and includes Firmware Update Server
  `0x1402` and BLOB Transfer Server `0x1400`. It is not one element, and
  `0x1400`–`0x1403` are not "Telink scene" models.

## 12. Open questions

What the binary does not settle, each with what the code does show and why
the rest cannot be read from it. Questions answered since — the poller as a
baud probe (§6), `0x29d4` as a divider (§3), the address at `0x8438d0` and
`0x19308` (§8), who receives `0xFEF0` (§6) — are now in the body.

- **The `AC`/`DF`/`C1` predicate** (§6). `0x84b634+66` becomes 2 right after
  a 25-byte message with a unicast address at bytes 23–24 is stored, and is
  cleared on the `B0 A0` erase path. That is the size and layout of Mesh
  Provisioning Data (NetKey 16, key index 2, flags 1, IV index 4, unicast 2),
  so "2 = provisioned" is the natural reading, but it is an inference from
  layout. What the value 38 in `0x84b5d0+10/+11` names is Telink SDK state;
  the SDK source is not in the corpus, and the code alone gives only the
  four stores of 38.
- **The system timer's rate.** The code is consistent with 16 ticks per µs:
  `0x18328`–`0x18338` computes `20000·r1 + 64000` ticks, and 20 000 ticks is
  1.25 ms (the BLE connection-interval unit) at 16/µs; the UART clock argument
  is 32 000 000 (`0x0e600`). The hardware rate is defined by the Telink
  datasheet, which is not in the corpus; a live measurement would settle it.
- **What `0x1f78` does to the chip** (the `[0x84cb54]` callee, §6). Its
  arguments are a mode, wake sources and a wake tick; `(1, 0x40, now + 64 000)`
  before the endless loop at `0x07d4` is a timer wake, `(0x80, 0x10, 0)` a
  non-timer wake. That the result is deep sleep, and that the timer wake
  reboots (making `B0 A0`/`DVRESET` a mesh erase followed by a reboot), is
  Telink hardware behaviour, defined in the datasheet, not in the image.
- **Pin names.** The pin-select routine `0x176ac` → `0x17064` decodes a pin
  as port = high byte and a one-hot bit = low byte, so `0x102`/`0x101` are
  port 1 bits 1 and 0, `0x204`/`0x180` port 2 bit 2 and port 1 bit 7, and
  SWSON's `0x80` port 0 bit 7. That ports 0/1/2 are A/B/C, and that PA7 is
  the SWS debug pin, is datasheet information, not in the corpus.
- **`0x2938(0x38)` against `0xA9`, and LK8720's `0x0999`** (§10). `0x2938`
  writes RF analog registers (`0x2938`–`0x2986`); which transmit power an
  index gives, and what `0x0999` configures, are register tables in the
  Telink datasheet, not in the image.
- **The FFF2/FFF3 length rule** (§9). The value is copied from `pkt+13`, and
  `pkt[6] − 3` fits a 4-byte DMA header, then type and length, the L2CAP
  length at `+6`, CID, ATT opcode and handle, which makes it the ATT value
  length. The packet layout itself is Telink's, not stated in the image.
- **A valid block at flash `0x78000`** (§4.3). None of the three images writes
  it (the only `0x5cc5` references are `0x2cdc` in LK8620 and LK8728B and
  `0x2d3c` in LK8720; no literal `0x78000` word exists), so it can only come
  from an external programmer or an earlier chip firmware, neither of which is
  in the corpus. The two live records report `FD 03` bytes other than the ROM
  default's ([../live/sl60iibi.md § Versions](../live/sl60iibi.md#versions),
  [../live/sl200iiibi.md § Versions](../live/sl200iiibi.md#versions)); either
  such a block or an MCU `AD` frame carrying `FF` bytes would give them, and
  the image alone cannot say which.
- **Pointer writes to the composition image** at `0x843744` (§2). Its four
  literal-pool words are only read through; excluding every store through a
  computed pointer needs whole-program pointer analysis, which static reading
  of literal pools does not give.
- **The row layout at `0x23764`** (§2) is fully read; whether Telink calls it
  `mesh_cmd_sig_func_t` is a naming question for the SDK source, not in the
  corpus.

## Appendix: reproducing the key claims
<!-- derives-from: tools/tc32/tc32dis.py @b861ecdf00 -->

Run everything from the repository root after defining these helpers. `D`
disassembles, `W` prints the little-endian word at an offset, and `X` hex-dumps
a number of bytes:

```bash
I=nocommit/firmware/bt-bins/LK8620_MESH_GD_v000066_20250403_beta.bin
D() { python3 tools/tc32/tc32dis.py "$@"; }
W() { python3 -c "import struct,sys;b=open(sys.argv[1],'rb').read();print(hex(struct.unpack_from('<I',b,int(sys.argv[2],16))[0]))" "$@"; }
X() { python3 -c "import sys;b=open(sys.argv[1],'rb').read();a=int(sys.argv[2],16);print(b[a:a+int(sys.argv[3],0)].hex(' '))" "$@"; }
```

| Claim | Command | Look for |
|---|---|---|
| Vendor rx, no CRC, FD/FC dispatch | `D $I 0x2ea0 0x38` | `tcmp r3,#253` at `0x2ec2`, `#252` at `0x2ec6`, `tjl 0x0e548` at `0x2ed4`; no CRC-table load |
| Pending block, retry | `D $I 0x2ed8 0x5c`; `D $I 0x3864 0x54`; `D $I 0x39ea 0x0c` | stores at `0x2edc`–`0x2f2c`; `tjl 0x0e548` at `0x39f0` |
| FD sub-dispatch, FD 04 dropped | `D $I 0x2f34 0x10` | `tcmp #1/#2/#3`, `tmov r0,#0` at `0x2f3e` |
| FD 03 reply layout | `D $I 0x2f44 0x4c`; `W $I 0x30d4` | `AF`, `30`, `+4` hi/lo, `+6`, `FF FF`; `0x84b15c` |
| FC requester save | `D $I 0x2f92 0x10`; `W $I 0x30d0` | `#172` → `[r3,#4]`; `0x843390` |
| FD 01 selector and record loads | `D $I 0x2fbe 0x100`; `X $I 0x30d0 0x3c` | branches to `0x3098` (A0), `0x3078` (A3), `0x30a0` (`03`), default `0x2fd8` |
| FD 02 immediate | `D $I 0x3016 0x1a` | `tmov r3,#102` at `0x3026` |
| Record boot values | `X $I 0x241c0 9` (A0); `X $I 0x23f48 9` (A3); `X $I 0x23f54 14` (reply buffer) | `08 a0 0a 1b 32 ff ff 01 f9`; `08 a3 0a 02 00 ff ff 01 7e`; `00 00 00 00 00 08 a0 0a 1b 32 ff ff 01 f9` (length at `+5`, then the A0 default) |
| `.data` copy | `D $I 0x0136 0x14`; `W $I 0x1ac`; `W $I 0x1b0`; `W $I 0x1b4` | `0x23ec4`, `0x843300`, `0x8438d8` |
| UART rx CRC and jump | `D $I 0x310c 0x56`; `W $I 0x3460` | CRC loop, `tjl 0x1c31c` with `#48`, `tcmp r1,#63`, `0x21a94` |
| Full UART table | `python3 -c "import struct;b=open('$I','rb').read();print([hex(struct.unpack_from('<I',b,0x21a94+4*i)[0]) for i in range(64)])"` | index `i` = sub `0xA0+i` |
| Record tail, last-frame buffer, flags | `D $I 0x3180 0x50`; `W $I 0x3470`; `W $I 0x3474`; `W $I 0x3478` | `0x8435fc`, `0x84352c` (`+5`, `+6`), `0x84b028` (`+17`, `+1`) |
| AC to requester | `D $I 0x31d0 0x22` | `tcmp r2,#172`, `tjl 0x02e08` |
| AD → `0x84b15c`, advert | `D $I 0x31f2 0x36`; `D $I 0x3274 0x0e`; `W $I 0x34a4` | stores `+2/+4/+6`, `tjl 0x02d94` |
| MCU version boot | `D $I 0x2c94 0x3c`; `W $I 0x2cdc`; `X $I 0x21b9c 8` | `0xF0<<11` read, `0x5cc5`, `c5 5c 01 00 00 00 00 ff` |
| Advert builder | `D $I 0x2d94 0x62`; `X $I 0x21ba4 31` | `GD_LED`, `[24]=0x66`, `[27]=0` |
| B0 dispatch and E0 acks | `D $I 0x3228 0x24`; `D $I 0x3282 0x60` | `E0 A0 FF…`, then the `0x84b144` arm |
| B0 A4 baud | `D $I 0x336e 0xd8`; `D $I 0x34c8 0x1a`; `W $I 0x34e0`; `D $I 0x2bf8 0x30`; `W $I 0x2c78` | `150<<14`, `0x03d09000`, `225<<17`; `0x173d8` with `0x01e84800` |
| Baud probe | `D $I 0x397e 0x14`; `D $I 0x3a06 0x04`; `D $I 0x3a8c 0x40`; `D $I 0x3b7c 0x34`; `W $I 0x3b74` | `tcmp r0,#40`; the index at `[r3,#1]` wrapping at 2; `150<<14`; `tjl 0x173d8`; `0x3d09000` |
| `0xFEF0` in the proxy filter | `D $I 0x71fe 0x08`; `W $I 0x7254` | `tjl 0x06ff4`; `0xfef0` |
| Reset one-shot | `D $I 0x3836 0x30`; `D $I 0x39c6 0x24`; `D $I 0x3b24 0x08`; `D $I 0x9980 0x6c` | `0x165d0` on `0x30000…0x3F000`, `0x70000…0x75000` |
| FFF2 commands | `D $I 0x3c84 0x190`; `X $I 0x21cd0 0x40` | the prefix compares, `tmov r0,#41` notifies, length `0x201` at `0x3e44` |
| FFF3 pipe | `D $I 0x3e4c 0x3a` | `tjl 0x0e548` from `pkt+13` |
| OTA gate | `D $I 0x77a4 0x18`; `D $I 0xd954 0x0c`; `D $I 0x71a6 0x06` | `0x848804` |
| Composition | `X $I 0x24308 0x3a` | `11 02 01 00 41 01 69 00 07 00 …` |
| LK8720 FD 04 and gate | `D nocommit/firmware/bt-bins/LK8720_MESH_GD_v000066_20250403_beta.bin 0x2f9e 0x54`; `… 0x78c8 0x10`; `… 0x3f86 0x06` | `AF 40 FF…`, `0x843c58`, `r0=7` |
| LK8728B guard | `D nocommit/firmware/bt-bins/LK8728B_MESH_GD_v000067_20260603_beta.bin 0x7a70 0x40`; `… 0x13380 0x30` | `#102`, `#3`, `r7=7` / `r0=5` |
| LK8728B FD 02 | `D nocommit/firmware/bt-bins/LK8728B_MESH_GD_v000067_20260603_beta.bin 0x3016 0x1c` | `#103`, `#3` |
