# The mesh stack as the app uses it

This is part of the APK evidence layer: it records only what the decompiled app does; conclusions combining layers live in [../consolidated/](../consolidated/). Citations and abbreviations are explained in [README.md](README.md#scope-and-evidence-standard).

## Mesh-stack items that touch the vendor protocol

Only the points that change what a vendor frame looks like or when it goes out.

- **Every Godox mesh send goes through the `MeshSend` queue** (MS:387-399);
  there is no separate path for requests that expect replies.
- **Retry count 0 per Telink message, resend at the app queue**, as described in
  the transport summary (`com/godox/d.java:415`; MS:354-360).
- **Segmentation is avoided by the extended bearer** when the connected node's
  firmware is at least 41 (MVM:1313-1321; NET:237-246). Several `F7`, `F9` and
  `FC` frames exceed 11 bytes of access payload once the 3-byte opcode is
  counted.
- **Online state does not come from the vendor protocol.** Node-publish support
  is on (`com/godox/ble/mesh/MineApp.java:150`), and the online refresh is a
  SIG Generic OnOff Get to `0xFFFF` (`f2.a(65535, …)`, MS:370). No vendor frame
  is sent for liveness; the only periodic vendor traffic is the battery sweep and
  the accessory sweep.
- **Accessory link sweep.** `invokeSuspend` of
  `com/godox/ble/mesh/meshnetwork/MeshElectronicMotionStateHelperKt$onMeshElectronicMotionStateObserver$1.java`
  did not decompile (`:77-87`, "Method dump skipped, instructions count:
  394"). Its surviving lambda counts replies and records `state > 0` as linked
  (`:57-62`), which matches the V2 LinkState read. The only file in jadx-out
  that names `CEA.onIndependentRequestElectronicMotionState` (CEA:318-335) is
  CommandExitApi itself, so which request the sweep sends is an open item.

The rest of this section is the mesh stack around the vendor frames: what a
client has to do the same way to talk to the same lights, and what the app
does with the network's keys.

### Connection and GATT

- **Services.** Mesh Provisioning `1827` (Data In `2ADB`, Data Out `2ADC`) and
  Mesh Proxy `1828` (`2ADD`, `2ADE`), both written without response
  (`T/t3.java:8-37`; TGC:602-612, 660-670). A service `7FDD` holding the right
  characteristic is accepted in place of either (TGC:499-515, 791-807). The
  `2ADE` CCCD is written `01 00` (TGC:886-899); the `2ADC` one only while
  provisioning (TGC:871-884, 1278-1282). Telink OTA is
  `00010203-0405-0607-0809-0a0b0c0d1912`/`…2b12`; the Godox side channel is
  `fff0`/`fff3` (see [GATT FFF0 side channels](ota.md#gatt-fff0-side-channels)).
  The Telink online-status characteristic `…1a11` is enabled locally but the
  request that would fill it, `MeshController.getOnlineStatus`, has no caller
  in the app (MC:1478-1479; `com/telink/ble/mesh/foundation/MeshService.java:108-109`).
- **Link.** `connectGatt(…, autoConnect false, transport LE)` with a 30 s
  connect timeout and high connection priority (TGC:984, 991-992); service
  discovery 300 ms after connecting (1600 ms if bonded), 5 s timeout, three
  tries (TGC:212, 227-236, 250-254); `requestMtu(517)` right after discovery
  (TGC:440-449). Connection priority is requested again 1000 ms after login,
  or 2000 ms when a status refresh was queued
  (`com/base/mesh/api/main/MeshLogin.java:126-131, 170-186`).
- **Order after discovery.** Notifications on, then — except while
  provisioning — one mesh beacon, then 200 ms later the proxy-filter setup
  (MC:316-327, 372).

### Advertisements the app reads

- **Adding lights** scans for the complete local name (AD type `09`) equal to
  exactly `GD_LED`, on service `1827` for unprovisioned and `1828` for
  provisioned lights (`com/godox/ble/mesh/meshnetwork/MeshNetWorkSearchHelper.java:89, 149`;
  `T/d1.java:52-85`; `T/m3.java:14-24`).
- **Manufacturer data** (AD type `FF`) is parsed into `md`, the AD payload
  after the type byte (`com/base/mesh/api/utils/ScanRecordUtil.java:26-53`);
  `ScanRecordUtil` gives no meaning to any of its bytes. From it
  (`com/godox/sdk/tool/DeviceInfoInterceptor.java:11-35`):

| Field | Bytes | Use |
|---|---|---|
| node type (`radioId`) | hex of `md[7] md[6]`, only if `md` is longer than 9 bytes | model lookup, firmware lookup |
| firmware version | `md[14] \| md[15]<<8 \| md[16]<<16`, if longer than 16 | the thresholds below |
| PA | `md[17]`, if longer than 17 | firmware matching |

- **Firmware-version thresholds** taken from that field:
  - **≥ 41**: extended bearer `GATT_ADV` when this is the connected node, else
    `NONE` (MVM:1313-1321; see the transport summary).
  - **< 73**: the app sends a Config Model Publication Set after provisioning;
    at 73 and above it only records a publication locally
    (`com/godox/ble/mesh/meshnetwork/ConfigPublishUtils.java:186-210`).
  - **≥ 85**: eligible for fast provisioning (below).

### Proxy filter, beacons and replay

- **Filter.** Set Filter Type whitelist (`00 00`), then Add Addresses with
  exactly two entries, the phone's own unicast address and `FFFF`
  (`T/h3.java:13-18`; `T/c3.java:15-22`; MII:87-89; NET:436-442, 812-838).
  The first Filter Status must report a whitelist, and its source becomes the
  "direct node" (NET:815, 822-823); the second completes login (NET:826-836).
  One 3000 ms timer, armed by Set Filter Type and cancelled only at login,
  covers both steps; on expiry Set Filter Type is resent, at most three times,
  then the link is dropped (NET:437-438, 801-805, 1114-1125; MC:1686-1695).
  The list holds no group address; the app's liveness uses publications to
  `FFFF` (below).
- **Beacons.** On connect the app sends one Secure Network Beacon (22 bytes),
  or a Private Beacon (27 bytes) if one was received on this connection
  (NET:1247-1264; `T/n3.java:19-29, 63-67`; `T/o1.java:21-48`). It accepts
  secure (`01`) and private (`02`) beacons and ignores other types
  (MC:776-789).
- **IV index.** A received IV is accepted if the local IV is `FFFFFFFF`, or it
  is larger by at most 42; smaller is rejected, and equal only clears an
  update in progress (NET:389-421). An increase clears the replay list and
  resets SEQ to 0 (NET:974-990). The phone starts an IV update itself only if
  its SEQ is at least `0xC00000` at connect (NET:1248-1256).
- **Replay protection.** Every received network PDU is checked per source:
  at the same IV index the SEQ must be larger than the last one seen, a larger
  IV index is accepted, a smaller one rejected (NET:686-712, stored at
  NET:342). The list is in memory only and is cleared on disconnect
  (NET:1176-1195; MC:734) and on an IV change. Proxy-configuration PDUs are
  checked too (NET:1292).
- **Transmit.** Every access message has TTL 10 (`T/m1.java:14`, no setter)
  and a 4-byte TransMIC (`T/m1.java:12`). SEQ is one 24-bit counter
  incremented per network PDU (NET:1106-1108), saved every 256 and restored
  rounded up to the next multiple of 256, per NetKey and provisioner address
  (NET:1027-1036, 1082-1090; `com/base/mesh/api/sp/BaseMeshSp.java:73-75, 175-209`).
  Queued PDUs go out one per 100 ms (see the transport summary; NET:1128-1147).

### SIG and Telink messages the app sends

| Message | Opcode | To | Content | Reliability | When |
|---|---|---|---|---|---|
| Generic OnOff Get | `8201` | `FFFF` | — | reply `8204`, as many responders as nodes currently online (MII:288-299) | at login (`com/base/mesh/api/main/MeshLogin.java:174`) and after adding lights; only with node-publish support, which is on (MS:365-373) |
| Time Status | `5D` | `FFFF` | 10 bytes: TAI seconds (5), then zeros except the zone byte `(UTC offset + DST) / 15 min + 64` (`T/q3.java:36-52`; `com/base/mesh/api/model/UnitConvert.java:16-19`) | unacknowledged, bypasses `MeshSend` | at login (`MeshLogin.java:169-186, 220-224`) |
| Config Model Subscription Add / Delete | `801B` / `801C` | node | element, group, model `0211:0000` (`T/x1.java:38`) | reply `801F`, 8 retries (MS:421-423) | adding a light to or removing it from a group |
| Config Model Publication Set | `03` | node | Generic OnOff Server `1000` publishes to `FFFF`, TTL `FF`, period 15 × 1 s, retransmit count 5 (MS:295-327) | reply `8019` | after provisioning, firmware < 73 only |
| Config Node Reset | `8049` | node | — | reply `804A`; 6 retries if the node is active, 1 if logged in, else 0 (MS:403-417) | deleting a light |
| Config Node Identity Set | `8047` | node | NetKey index, `01` | reply `8048` | GATT OTA to a node that is not the connected proxy (MC:1018-1024, 1194-1201) |

- Control never uses SIG models. `MeshOnOff`, the only Generic OnOff Set
  sender, has no caller (`com/base/mesh/api/main/MeshOnOff.java` is its only
  reference); power is vendor `FE`.
- Received SIG statuses are parsed by the Telink table (`T/t1.java:69-130`);
  the only vendor opcode added is `0x0211F1`. `MeshTakeMsg` passes `(src,
  params)` on and does not look at the destination
  (`com/base/mesh/api/main/MeshTakeMsg.java:98-116`).

### Provisioning and key binding

- **PB-GATT, No OOB.** The auth value is 16 or 32 zero bytes whenever the
  device offers No OOB, because no static-OOB entry is ever stored and
  `isNoOOBEnable` defaults to true (`T/p2.java:515-535`; MII:55, 279-286;
  `com/base/mesh/api/sp/BaseMeshSp.java:123-129`). Invite is resent every 5 s
  and fails at 15 s; the whole run times out at 60 s (`T/p2.java:361-370,
  427-433, 489`). Provisioning data: NetKey, index 0, flags 0, IV index,
  unicast (`com/telink/ble/mesh/entity/ProvisioningDevice.java:106-110`;
  MC:1173-1179).
- **Unicast address.** `max(provisionIndex, highest node address + 2)`, with
  the element count assumed to be 2 unless the scan supplies one (MII:244-273;
  `com/base/mesh/api/main/MeshInNetwork.java:477-485`).
- **Binding**, over the GATT bearer with a 30 s timeout (`T/i.java:278-281,
  319`; `MeshInNetwork.java:406`), 500 ms after proxy login (MC:1027-1033):
  Composition Data Get page `FF` (`T/u.java:17`), AppKey Add with key indexes
  0 (`T/e.java:33-35`), then Model App Bind of every model that is not
  device-key only, which includes Health Server and Client, and of every
  vendor model; vendor bind failures are ignored (`T/i.java:102-115`;
  `com/telink/ble/mesh/core/message/MeshSigModel.java:10-31`). A node whose
  UUID matches the built-in Telink demo table (`vid 0x0211`, one-byte pid)
  gets AppKey Add only (`MeshInNetwork.java:381-397`;
  `com/base/mesh/api/model/PrivateDevice.java:9-39`).

### Fast provisioning

- **When.** Only for lights advertising firmware ≥ 85, and only when at least
  four of them are added at once; otherwise, and for the lights below 85 in a
  mixed batch (which go first), PB-GATT
  (`com/godox/ble/mesh/meshnetwork/MeshNetWorkAddOrRemoveHelper.java:38-39, 386-418`).
- **How.** Telink vendor opcodes `C5`–`CD` on company `0x0211`, all sent to
  `FFFF` (`T/h2.java:304-312`). After two RESET_NETWORK (`C5`) on the user
  network the phone switches to **Telink's published default network**: NetKey
  `a1d7364cd842ad18c17c74656c696e6b`, AppKey
  `a2964771734fbd76e3b474656c696e6b`, IV index `0x12345678`, key indexes 0
  (`com/telink/ble/mesh/entity/FastProvisioningConfiguration.java:14-42`;
  MC:2047-2069). There it collects addresses (`C6`/`C7`), assigns them
  (`C8`/`C9`), and sends PROV_DATA_SET (`CA`): the **user** NetKey, index, IV
  index (big-endian), AppKey index and AppKey, 44 bytes (`T/q0.java:559-583`),
  protected only by the default keys. Confirm is `CB`/`CC` and completion
  `CD`; overall timeout 180 s (`T/q0.java:515`).
- **Device key** of a fast-provisioned node is its 6 MAC bytes as they arrive
  in `C7` (least significant first), then ten zero bytes
  (`com/telink/ble/mesh/entity/FastProvisioningDevice.java:36-46`).

### Groups, publication and online state

- **Groups** are `0xC000 | n`, `n` one more than the larger of the highest
  existing group and a per-NetKey counter kept in preferences
  (`com/godox/sdk/model/MeshInfo.java:103-111`; MII:93-103). Only the vendor
  model `0211:0000` is subscribed. Group control sends the group's own stored
  mode frame to the group address, unacknowledged (see
  [Groups](state.md#groups-and-several-lights)).
- **Online state.** Each Generic OnOff Status restarts a per-node timer of
  period × max(2, 3) + 5 = 45 005 ms, after which the node is offline
  (`com/base/mesh/api/model/NodeInfo.java:54-69, 443-477`). A refresh marks
  every node offline silently and reports those still offline after
  nodes × 500 ms, clamped to 6–60 s
  (`com/base/mesh/api/main/MeshNodeStatusChange.java:283-298`); a GATT
  disconnect marks them all offline (`MeshLogin.java:393-398`).

### Network data and key sharing

- **A new mesh** gets a random NetKey and AppKey, IV index 1, provisioner
  address 1 and unicast range 1–513 (MII:105-132).
- **The exported mesh JSON** (Telink V1 format, the default) contains the
  NetKey, AppKeys and every node's device key
  (`com/godox/sdk/json/imp/MeshStorageImpV1.java:75-81, 394-398`). A shared
  scene carries this JSON in plain text; a scanned share code downloads it and
  imports it
  (`com/godox/ble/mesh/ui/home/mainbase/BaseMainActivity$startScanCodeEvent$1.java:39-49`).
- **Before importing** the app sends the NetKey in the query string of a plain
  HTTP request, `GET http://godox.light.belvie-iot.com/api/provision/queryAndSync?app_uuid=…&network_key=<NetKey hex>&address=<highest unicast>`,
  and takes the provisioner address from the answer
  (`com/godox/ble/mesh/base/CommonViewModel.java:168-194, 362-375`). An
  imported network gets the range `[address, address + 512]`
  (`MeshStorageImpV1.java:559-569`).

### Present in the app but not used

- **An over-the-air reset advertisement.** `FDSResetDeviceApi` can advertise,
  as a non-connectable 128-bit service UUID, `00 00 AD A0`, then eight bytes
  (the target's six MAC bytes and `F0 FF`) XORed with a key built from a
  resource constant and two random bytes, then the two random bytes, a CRC-8
  (polynomial `0x07`) over the eight, and `00`
  (`com/godox/sdk/api/FDSResetDeviceApi.java:120-150`;
  `com/base/mesh/api/utils/EncryptionUtils.java:26-93`; `com/godox/b.java:51-100`).
  Its only entry point, `FixtureNfcAddFragment.onMeshNetWorkDevice2AirReset`,
  is `@Deprecated` with a note that over-the-air reset is no longer used, and
  has no caller (`com/godox/ble/mesh/ui/fixture_add/FixtureNfcAddFragment.java:857-864`).
- Mesh DFU (BLOB / Firmware Update), remote provisioning and certificate-based
  provisioning are in the Telink SDK with no caller in the app.
