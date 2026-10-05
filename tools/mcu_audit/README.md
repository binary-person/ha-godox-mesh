# Main-MCU audit tools

Reproduces the audit in [docs/firmware/mcu/README.md](../../docs/firmware/mcu/README.md)
("Audit: what each published image does with a command received while off")
and checks the family membership hand-kept in
[docs/firmware/mcu-families.json](../../docs/firmware/mcu-families.json). The
images are Cortex-M Thumb code, disassembled with capstone (a dev dependency).
None loads at `0x08000000`: each sits behind a bootloader of 16–64 KB. An
image's vectors usually *fit* at `0x08000000` as well, which proves nothing, so
the base is the one (in 4 KB steps) at which the reset vector lands on Keil's
reset stub (`ldr r0,=SystemInit; blx r0; ldr r0,=__main; bx r0`).
`tests/test_mcu_audit.py` pins every image's base. Every address
the tool prints or takes is at that base; `disasm` prints the base it used.

The images are vendor material and are **never committed**. By default they are
read from the gitignored `nocommit/firmware/`: `mcu_lk8620/`, `mcu_lk8720/` and
`mcu_lk8728b/` (files named `<radioId>_<name>.bin`), plus the loose
`ML80BiV105.bin`, `SL200RF_V113.bin`, `SL300RF_V113.bin` and `ul150.bin` (UL150Bi
II `V1.02`). Point elsewhere with `--corpus DIR`. How to fetch them:
[docs/public-api/firmware-api.md](../../docs/public-api/firmware-api.md).

Run everything from the repository root:

```bash
uv run python tools/mcu_audit/audit.py [--corpus DIR] <subcommand> ...
```

Subcommands that take `[IMAGES]` run over the whole corpus when none are given.
A full-corpus run takes about a minute.

| Subcommand | What it establishes | Backs |
|---|---|---|
| `membership [--families F]` | Checks every `images` entry against the corpus by its stated method (below); exits 1 on any disagreement. Also checks that the FE/F0 half of the C1 check passes for every C1 image and for no other. | mcu-families.json `images[*].family` / `membership` |
| `dispatch [--all] [IMAGES]` | The UART receive dispatcher (the first sub-command dispatcher that handles `E0`, `FD` or `FE` and not `E1`) and its sub-command → handler map, from `cmp #0xE0..0xFF` chains and `tbb`/`tbh` tables. `--all` lists every dispatcher found. | mcu/README.md "Receive dispatch" (UL150Bi II) and "`F3` is almost never handled"; the `FE`/`F0` handler addresses cited as anchors |
| `builders [IMAGES]` | Report builders: `mov rX,#0xA0` / `#0xA3` stored as the first byte of a frame. | mcu/README.md `A0`/`A3` report addresses; the report column of the audit table |
| `fingerprint [IMAGES]` | Normalised fingerprints of the `FE` handler (20 instructions), `F0` handler (30) and first `A0` builder (40): literal-pool loads masked, call targets masked, branch targets made relative. | the clustering in mcu/README.md's audit; `membership: fingerprint` |
| `handlers --case XX [-n N] [IMAGES]` | Clusters images by the fingerprint of any one sub-command's handler. | cluster exploration behind the audit table |
| `verify [IMAGES]` | The C1 ("flag-only power") pattern: `FE` computes `PWR = 1 & ~frame[1]` and saves nothing; `F0` stores 1 to `PWR` and a halfword to `STATE`; an `A0` builder reads `STATE`. Prints `PWR`, `STATE` and the builder, or `FE-not-flag-only`. | mcu/README.md C1 row ("`FE` writes a flag only", "`F0` turns the light on", "reads the live brightness variable"); `membership: semantic` |
| `identical [IMAGES]` | Groups of byte-identical images (SHA-256). | mcu/README.md "Several are byte-identical"; `membership: identical` |
| `disasm IMAGE [ADDR] [--case XX] [-n N]` | Annotated disassembly at the image's own base, with literal loads resolved; `--case` starts at that sub-command's handler. | the addresses cited in mcu/README.md, read by hand |
| `xref IMAGE ADDR...` | Code that loads an address from the literal pool. | the hand-read variable readers/writers in mcu/README.md "Limits" |
| `access IMAGE VAR [SPAN] [-w]` | Loads and stores that touch `VAR..VAR+SPAN-1` through a literal base register (not through computed pointers). | the same |

## Membership methods

`membership` reproduces three of the four methods in mcu-families.json:

- **identical** — byte-identical to another image the JSON puts in the same family.
- **semantic** — the family is C1 and `verify` passes in full. The check is
  written for the C1 pattern only; no other family uses this method.
- **fingerprint** — at least one of the `FE`, `F0` and `A0`-builder fingerprints
  equals that of a non-identical image in the same family, and none equals that
  of an image in another family. The output names which fingerprints matched
  which image, and that image's own method.
- **traced** — read instruction by instruction; reported as not reproducible.

`tests/test_mcu_audit.py` runs `membership`, the cross-check and the
byte-identical groups against the docs whenever the local corpus exists, and
skips otherwise.

## Limits

These are heuristics over a linear sweep. A dispatcher or builder written
another way is not found, and `access` misses anything reached through a
computed pointer. Matching fingerprints say the functions match, not the whole
image. Nothing here tests the light's output.
