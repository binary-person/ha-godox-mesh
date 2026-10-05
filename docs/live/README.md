# Live hardware records

What real lights did when tested. These are the third evidence layer: the
firmware ([../firmware/](../firmware/)) and the vendor app
([../apk/README.md](../apk/README.md)) say what *should* happen and why;
these records say what *did*, with raw frames. Where a record and an analysis
document disagree, the record wins and the analysis document is corrected.

| Light | Record | Last tested |
|---|---|---|
| SL60II Bi (003A) | [sl60iibi.md](sl60iibi.md) | 2026-09-22, BT firmware 0x66 |
| SL200III Bi (003F) | [sl200iiibi.md](sl200iiibi.md) | before 2026-09-22; pending re-test |

## How a record is made
<!-- derives-from: src/godox_mesh_bt/research/live_probe.py @9aae1666bd -->

Every experiment is in `godox_mesh_bt.research.live_probe`:

```bash
uv run python -m godox_mesh_bt.research.live_probe --list
uv run python -m godox_mesh_bt.research.live_probe records \
    --device <address> --state mesh_state.json --log run.log
```

Each run opens one proxy connection and logs every inbound access message with
its source, destination, sequence number and opcode, so the output is the
evidence. The light must be provisioned and its app key bound first
(`godox-mesh provision`, then `godox-mesh rebind`).

| Experiment | Establishes |
|---|---|
| `records` | which status records answer, and the versions |
| `echo-timing` | the echo-then-report sequence after a command |
| `mode` | which record tracks the current mode |
| `effects` | which effect symbols the MCU accepts |
| `speed-table` | how effect speed resolves |
| `limits` | clamping, tenths, bursts, and a poll racing a command |
| `brightness-sweep` | every brightness value, sent and reported |
| `panel-log` | what panel changes do to the records (needs someone at the panel) |
| `verify` | re-checks every specific claim in a record and prints PASS/FAIL per finding ID; run it to confirm a claim still holds |

## Writing up a result

A record states the light, its `radioId`, both firmware versions and the date;
quotes frames rather than paraphrasing them; and keeps each observation next to
what the firmware or app layer predicted. Per-model conclusions that change
behaviour — defaults, quirks — go into
[../consolidated/models/model-notes.json](../consolidated/models/model-notes.json),
which the capability generator reads.
