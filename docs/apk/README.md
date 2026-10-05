# The vendor app (APK evidence)

This is the APK evidence layer: it records only what the decompiled app does;
conclusions combining layers live in [../consolidated/](../consolidated/).

What the Godox Android app, **Godox Light 4.1.0**, sends and receives on the
Godox vendor protocol, read out of its decompiled source. It is read alongside
these evidence layers:

| Layer | Where | What it can prove |
|---|---|---|
| APK | this directory | what the vendor app builds, sends, parses and ignores |
| Firmware | [../firmware/bt-chip.md](../firmware/bt-chip.md), [../firmware/mcu/README.md](../firmware/mcu/README.md) | what the Bluetooth chip and MCU images do with a frame |
| Live hardware | [../live/](../live/) | what a real light answers |

The layer is split by subject:

| File | What the app does about |
|---|---|
| [commands.md](commands.md) | every frame it builds, sends and parses; the register protocol; `DF` reports |
| [state.md](state.md) | its own copy of each light's state, and what it sends from it |
| [mesh.md](mesh.md) | the mesh stack: connection, advertisements, provisioning, keys, groups |
| [ota.md](ota.md) | the GATT side channels: pixel upload, MCU and Bluetooth firmware updates |

## Scope and evidence standard

- **APK only.** Every statement below cites the decompiled app. Nothing here
  says what a light does. Where that matters the text says "see docs/live/",
  and makes no claim about the result.
- **Citations** are `file:line` under `nocommit/apk/jadx-out/sources/`. These
  abbreviations are used:

| Short | File |
|---|---|
| GCA | `com/godox/agm/GodoxCommandApi.java` |
| SDC | `com/godox/agm/SendDataCallback.java` |
| GO | `com/godox/agm/GodoxOrder.java` |
| MVM | `com/godox/ble/mesh/ui/home/viewmodel/MainViewModel.java` |
| CEA | `com/godox/ble/mesh/ui/fixture_api/CommandExitApi.java` |
| FNMF | `com/godox/ble/mesh/ui/home/more/FixtureNodeMoreFragment.java` |
| MCVM | `com/godox/ble/mesh/ui/motion/MotionControlViewModel.java` |
| PLCM | `com/godox/ble/mesh/ui/fixture_control/pixel_light/PixelLightControlManager.java` |
| UFVM | `com/godox/ble/mesh/ui/firmware/vm/UpdateFirmwareViewModel.java` |
| MS | `com/base/mesh/api/main/MeshSend.java` |
| MGMU | `com/base/mesh/api/main/MeshGattMcuUpgrade.java` |
| NET | `com/telink/mesh/a2.java` (Telink network/transport layer, obfuscated) |
| MC | `com/telink/ble/mesh/foundation/MeshController.java` |
| TGC | `com/telink/ble/mesh/core/ble/a.java` (Telink GATT connection, obfuscated) |
| MII | `com/base/mesh/api/model/MeshInfoImp.java` |
| T/ | `com/telink/mesh/` (other obfuscated Telink classes) |
| FCVM | `com/godox/ble/mesh/ui/fixture_control/FixtureControlViewModel.java` |
| FCVM-on | `…/fixture_control/FixtureControlViewModel$sendCurrentLightSwitchAndSyncModeData$1.java` |
| FCVM-out | `…/fixture_control/FixtureControlViewModel$sendOutSideLightSwitchAndSyncModeData$1.java` |
| FLJ | `com/godox/ble/database/table/FixtureLightJson.java` |
| FN | `com/godox/ble/database/table/FixtureNode.java` |
| SCF | `com/godox/ble/mesh/ui/fixture_control/SceneControlFragment.java` |
| FNLF | `com/godox/ble/mesh/ui/home/list/FixtureNodeListFragment.java` |
| FNTB | `com/godox/ble/mesh/ui/home/bean/FixtureNodeTreeBean.java` |
| SPVM | `com/godox/ble/mesh/ui/fixture_preset/viewmodel/ScenePresetViewModel.java` |
| SPLF | `com/godox/ble/mesh/ui/home/list/ScenePresetListFragment.java` |
| BCU | `com/godox/ble/database/BoxCoverUtil.java` |
| BMH | `com/godox/ble/database/BoxMultiHelper.java` |
| CCU | `com/godox/ble/mesh/ui/home/helper/ContentCoverUtil.java` |
| FMVM | `com/godox/ble/mesh/ui/fixture_control/material/FixtureMaterialViewModel.java` |
| FMLF | `com/godox/ble/mesh/ui/fixture_control/material/FixtureMaterialLibraryFragment.java` |
| POA / OOA | `com/godox/ble/mesh/ui/remote_help/util/PassivityOrderApi.java` / `OperateOrderApi.java` |
| MF/ | `com/godox/ble/mesh/modelfixture/` (the per-mode state classes) |
| MODE/ | `com/godox/ble/mesh/ui/fixture_control/mode/` (the mode screens) |
| DQU | `com/godox/ble/mesh/util/DeviceQueueUtils.java` |

- **Evidence standard.** The body states only what the cited source shows.
  Some things rest on a method jadx failed to decompile, or on a name or
  constant that no code interprets. Those are listed as questions under
  [Open items](#open-items).
- Enum constants in the jadx output are often rendered as unrelated library
  constants that happen to share the value. Where that happens the numeric value
  is resolved and both are cited. Example: `GodoxOrder.GATT` is written as
  `CipherSuite.TLS_DH_DSS_WITH_CAMELLIA_128_CBC_SHA256` (GO:20), which is 187 =
  `0xBB` (`org/spongycastle/crypto/tls/CipherSuite.java:86`).

## Transport summary

| Item | Value | Evidence |
|---|---|---|
| Request opcode | `0x0211F0` (`SEN_OPCODE = 135664`) | `com/godox/sdk/api/FDSMeshApi.java:39`, `:231-233` |
| Response opcode | `0x0211F1` (`RES_OPCODE_F1 = 135665`) | `FDSMeshApi.java:38` |
| Only registered reply opcode | `0x0211F1` | `com/godox/sdk/MeshApp.java:87` |
| Network send interval | 100 ms (`setNetPktSendInterval(100L)`) | `com/godox/ble/mesh/MineApp.java:151` |
| Telink retry count per vendor send | 0 | `com/godox/d.java:415`; `com/telink/mesh/m1.java:74` |
| Reliable-message timeout | 1280 ms | MS:387-391; `m1.java:16` |
| Reply fan-in | Telink `VendorMessage` → `MeshTakeMsg.performed` → `onTakeMsg(src, params)` → `SDC.onResponse` | `com/base/mesh/api/main/MeshTakeMsg.java:97-116`; `com/godox/g.java:21-28`; SDC:271-275 |

**Reliable versus unacknowledged.** Every builder ends in
`sendData(address, frame, isResponse ? RES_OPCODE_F1 : -1)` (GCA:119, GCA:134).
`MeshSend.createVendorMessage` marks the message reliable, with one expected
responder, whenever the response opcode is not `-1` (MS:148-161;
`m1.o()` is `i() != -1`, `m1.java:118-120`). "Reply expected" in the tables
below means exactly this flag.

**Reliable-message engine (Telink).**

- One reliable message is in flight at a time. A second one fails with
  "unsegmented reliable message send err: busy" (NET:625-628).
- A reply completes the message when its opcode equals the response opcode and,
  for a unicast destination, its source equals the destination (NET:374-386).
  The Godox payload is not inspected for this match.

**App queue (`MeshSend`).** Every vendor send, reliable or not, goes through one
queue, `sendList` (MS:120-146).

- An unacknowledged message is removed as soon as it is handed to the stack
  (MS:262-270).
- A reliable message stays at the head until the stack reports
  `MSG_PROCESS_COMPLETE` (MS:346-352).
- On `MSG_PROCESS_ERROR` the head is **not** removed. After the message's retry
  interval (1280 ms) `nextSend()` sends the same head again (MS:354-360,
  MS:288-292, MS:178-188). The app therefore keeps resending a reliable request
  that gets no reply, and later messages wait behind it.
- A send flag stuck for more than 3000 ms is cleared on the next enqueue
  (MS:134-136).

**Power is sent twice.** `changeLightSwitch` calls `sendAgreementDataV2(254, …)`
twice in a row with the same bytes (GCA:481-485). No other command is
duplicated.

**Extended bearer.** Telink's unsegmented access-payload limit is 11 bytes. It
is 225 bytes when the negotiated MTU is at least 225 and the extend-bearer mode
is `GATT_ADV` (or `GATT` with the destination equal to the directly connected
node) (NET:237-246; enum mapping NET:148-156). The app selects `GATT_ADV` when
the connected node's advertised firmware version is at least 41, otherwise
`NONE` (MVM:1313-1321). Which Godox frames therefore travel segmented depends on
the connected node.

## Open items

None for the app as a whole; each file lists its own. What a light does with a
frame is outside this layer (see the scope note above).
