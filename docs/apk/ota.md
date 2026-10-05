# GATT side channels and firmware updates

This is part of the APK evidence layer: it records only what the decompiled app does; conclusions combining layers live in [../consolidated/](../consolidated/). Citations and abbreviations are explained in [README.md](README.md#scope-and-evidence-standard).

## GATT FFF0 side channels

Service `0000fff0-…`, characteristic `0000fff3-…`
(`com/godox/agm/GodoxGATTAgreementKt.java:9-10`). Notifications are enabled by
`enableGodoxGattAgreementNotify` (GCA:544-546), called at MVM:371, MVM:1192 and
MVM:1469. Two features use the channel; nothing else does.

### Pixel-light upload and download

Every frame is `BB len 05 01 rw n …`, written with no mesh address (GCA:566-575,
762-781).

| Frame data (after `BB len`) | Purpose | Builder | Caller |
|---|---|---|---|
| `05 01 01 (3P+7) 01 nn et sp fs fi bi R G B …` | upload one bag of `P` pixels | GCA:770-781 | PLCM:163 |
| `05 01 00 07 01 nn FF FF FF fi bi` | request one frame | GCA:762-764 | PLCM:206 |
| `05 01 rw 06 80 nn s0 s1 s2 s3` | sum check, 32-bit **little-endian** | GCA:571-575 | PLCM:149 (write), PLCM:228 (read) |
| `05 01 01 03 06 nn sp` | slot speed, deprecated but called | GCA:566-569 | PLCM:373 |

- Pixel levels are `coerceIn(round(v * 6 / 255 * brightness / 100), 0, 6)`,
  three bytes per pixel in R G B order (`GodoxCoverUtil.java:152-154, 185-206`;
  `PIXEL_MAX_OUTPUT = 6` at `:21`). Brightness is folded into the levels.
- A bag is 56 pixels (`…/pixel_light/PixelFrameBatchSender.java:300`), so an
  upload frame is `3·56 + 14 = 182` bytes.
- The sum-check value is the little-endian encoding from
  `GodoxCoverUtil.intToBytesLittleEndian` (`GodoxCoverUtil.java:144-146`); the
  sender accumulates `sumUnsigned(pixelBytes)` from each bag (GCA:780).
- Replies are matched only by source address and `dataType`
  (PLCM:333-362); slot, frame and bag numbers are not compared.

The upload/download state machines (retries, timers, resend accounting) are
not reproduced here.

### MCU firmware update

`MeshGattMcuUpgrade` writes its own `CC`-framed protocol to the same
characteristic, always `WRITE_NO_RESPONSE`, with a 20 ms delay once the new
protocol is negotiated (MGMU:178-199).

| Frame | Layout | Lines |
|---|---|---|
| start | `CC 50 verH verL pagH pagL L3 L2 L1 L0 sumH sumL`; `pag` = `Math.ceil(length / pagDataSize)` on two `int`s, so the division truncates first and `pag` is `floor(len / 64)`; `L` = file length big-endian, `sum` = 16-bit big-endian sum of the 8 bytes `ver..L0` | MGMU:296-306; sum at `com/base/mesh/api/utils/ByteUtils.java:109-123` |
| data | `CC 40 idxH idxL <pagDataSize bytes, FF-padded> sumH sumL`; sum over the payload only | MGMU:268-287 |
| ack (from device) | `BB 40 55` | MGMU:345-356 |
| resend request | `BB 40 03 idxH idxL` | MGMU:358-369 |
| error | `BB 40 xx`, `xx` passed through as the error code | MGMU:347-348 |
| new-protocol parameters | `BB 50 DSH DSL PCH PCL RPH RPL …`, at least 12 bytes: packet size, packet count, packets per ack | MGMU:328-340 |

- Default packet size 64 (MGMU:35, `DEF_PKG_DATA_SIZE`), so a default data frame is 70 bytes.
- The notify handler filters on `fff0`/`fff3` and length ≥ 3 (MGMU:325-327).
- The version argument is always 0 (UFVM:461), so the start frame carries
  `00 00`.
- Timers: 60 s to connect, 30 s for the first reply, 6 s per packet in the old
  protocol (MGMU:36-40, 249, 305, 412).
- **A partial last page is never sent** in the old protocol: sending stops at
  `sendIndex >= pagCount` (MGMU:270), and `pagCount` is truncated (above). In
  the new protocol the device's `BB 50` packet count replaces it (MGMU:328-340).
- **The old protocol does not wait for the last packet's ack.** It declares
  success 3000 ms after sending it (MGMU:227-240, 254-265).
- **No retries, and no failure on a lost link.** `connectRetryIndex` is set to
  3 (MGMU:81, 111) and never read. A connect failure or disconnect is error 11
  only while `sendIndex < pagCount`, and otherwise success (MGMU:145-155); since
  `pagCount` is 0 until the start frame, a connection that never comes up is
  reported as success. The connect callback is replaced by a no-op after its
  first call (`com/base/mesh/api/main/MeshGattUtils.java:193-194`), so a
  disconnect mid-transfer is not reported at all, and the new protocol has no
  timer (MGMU:201-215).
- **`BB 40 03 hi lo` always fails in the old protocol**: the resend bound
  `(newAgmSendTimes - 1) * dataResPackage - 1` is −2 there, so every index is
  error 18 (MGMU:362-366).
- **Error codes** passed to `onFailed`: 3 short resend request (MGMU:359), 10
  empty file (:388), 11 link lost with packets outstanding (:146), 14 no
  connection in 60 s (:311, :412), 15 first reply or packet ack timeout (:293),
  16 write rejected (:196), 18 resend index out of range (:366), anything else
  the device's own byte (:348). A rejected start write reports 16 and then 15,
  because the 30 s timer is re-armed after the failure (MGMU:193-196, 304-305).
- If the app-ID check fails, `startUpgrade` returns with no callback
  (MGMU:385). Mesh auto-connect is skipped while an MCU update runs
  (MVM:1207-1209).
- These `BB 40 …` and `BB 50 …` notifies also enter `SendDataCallback`, which
  treats `BB` as a register reply (SDC:120, 257-269). `BB 40 55` and
  `BB 40 03 hi lo` are shorter than 6 bytes and are dropped (SDC:121-124); a
  `BB 50` frame is parsed with `data[2]` as an order type.

### Ordering of `FD 04` and the two OTAs

`startUpdateFirmwareChannel` (UFVM:399-421) splits on category, with BTF
mapped to case 1 and MCUF to case 2 (UFVM:146, 150):

- **MCUF**: straight to `startMcuOTAWithOtaData` (UFVM:405, 461). **No `FD 04`
  is sent before an MCU update.**
- **BTF with `paValue == 1`**: `waitOpenPaUpdateComplete` sends `FD 04` up to 6
  times (`…$waitOpenPaUpdateComplete$1.java:149-164`), each waited on with a
  10 000 ms timeout (UFVM:373-374), then runs the Telink OTA.
- **BTF otherwise**: Telink OTA directly (UFVM:418).

What a given Bluetooth chip does with `FD 04` is firmware and hardware
evidence; see [../firmware/bt-chip.md](../firmware/bt-chip.md) and [../live/](../live/).
