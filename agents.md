# Agent Instructions

## How this repository describes itself

Two things, both small:

**Import boundaries** are enforced by `tests/test_boundaries.py` against the
real import graph — five rules, relative imports resolved, nested rules unioned
rather than overridden. That file is the authority on which part may depend on
which; there is no separate description to keep in step with it.

**Derivation markers** say what each hand-written spot was written from, with a
hash of that upstream: `<!-- derives-from: <target> @<hash> -->` in Markdown,
`# derives-from: <target> @<hash>` in code. When an upstream changes,
`tests/test_markers.py` names every spot that derives from it. Review each spot,
update it if needed, and only then re-stamp it with
`uv run python scripts/markers.py restamp <file>`. A re-stamp says "reviewed".
Tools declare `# produces:` and list their inputs as hashless `derives-from`
lines; each has a regeneration test. An input that exists only locally (vendor
material under the gitignored `nocommit/`) is declared
`# derives-from-local: <path>`: recorded in the graph, never resolved by the
check, so a clean checkout passes. The whole graph is generated into
[ir/repo.json](ir/repo.json) (`scripts/markers.py graph`).

**Counts** about the model set are never typed into prose: they sit in
`<!-- counts:NAME -->…<!-- /counts -->` fences that
`scripts/generate_model_support.py` refills from `ir/models.json["counts"]`
(computed by `scripts/build_ir.py`). Edit the prose around a fence, never the
number inside it; to quote a new number, add it to `counts` first.

The only marker is `derives-from` (with its local-only form), and every one is
recomputed on every test run. A larger scheme once lived here — zone files, per-file markers with
declared rules, a collector — and seven of its fifteen rules could never fire.
Do not add marker keys that are not checked mechanically.

**Traceability** is generated: [docs/traceability/](docs/traceability/README.md)
(from [ir/trace.json](ir/trace.json), `scripts/build_trace.py`) links every frame
and reply in `protocol_spec.json`, every conclusion, every capability and every
option to the library, integration and test code, from the call graph and the
markers. A review of propagation starts from its
[gaps](docs/traceability/gaps.md) and judges *meaning*; it never hunts for links
by reading code. Each conclusion's `**Frames:**` line names the spec frames whose
code must honour it; the trace reports any such frame whose code chain carries no
marker for it. When you make code rely on a conclusion, mark the point that
relies on it.

Facts that belong to no one file — what is deliberately absent, the known gaps —
are in [docs/README.md](docs/README.md), with the map of the documentation
layers.

Start with [docs/README.md](docs/README.md) and [ir/repo.json](ir/repo.json):
between them they say which files are generated and by what, and what derives
from what. Never hand-edit a file that a tool `produces`.

## Prime Directive

Do not proceed with work when there are unanswered questions.

If you have questions, stop as soon as you have them and ask before proceeding. Do not guess, do not fill in missing requirements silently, and do not continue implementation while a decision is unclear.

## Project Workflow

This is a Python package managed with `uv`.

- Use `uv` to manage the package environment.
- Use `uv add` to add runtime dependencies.
- Use `uv add --dev` to add development dependencies.
- Do not edit `pyproject.toml` directly to add or remove dependencies.
- Run project commands through `uv run`.

Examples:

```bash
uv add bleak
uv add --dev pytest ruff pre-commit ty
uv run pytest
uv run ruff check .
uv run ty check
```

## Testing

Use test-driven development.

- Write or update tests before implementing behavior.
- Use `pytest` as the test framework.
- Run tests with `uv run pytest`.
- Keep tests focused on behavior.
- Use fixtures where they make setup clearer and reduce duplication.
- Organize tests so protocol logic, BLE client behavior, capture parsing, and CLI behavior can be tested separately.
- Hardware-dependent tests must be opt-in and must not run during the default test suite.

## Linting And Type Checking

Use:

- `ruff` for linting.
- `pre-commit` via `prek`/`pre-commit` workflow as configured for the project.
- `ty` for type checking.

Run checks through `uv run`, for example:

```bash
uv run ruff check .
uv run ty check
uv run pytest
```

## Dependency Policy

- Add dependencies only when they are needed for the current task.
- Prefer small, well-maintained dependencies.
- Keep Bluetooth runtime dependencies minimal; `bleak` is the expected BLE client library.
- Keep reverse-engineering tooling dependencies as development dependencies unless they are required by the shipped package.

## Implementation Style

- Keep protocol encoding pure and testable without hardware.
- Keep live Bluetooth code behind narrow interfaces that can be mocked in tests.
- Preserve raw-research commands separately from stable high-level SDK commands.
- Validate user inputs before sending Bluetooth writes.
- Do not send guessed control packets as part of high-level behavior.
