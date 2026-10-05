#!/usr/bin/env python3
"""Download the Godox firmware corpus, so the measurements can be re-derived.

`firmware-measurements.json` is measured from Godox's firmware images. Those are
their copyrighted work and are not in this repository -- but they are served by
Godox's own public endpoint, and every download URL and expected size is already
in the committed `firmware-coverage.json`. So the corpus is *reconstructible*
even though it is not redistributable, and the derivation chain is complete:

    firmware-coverage.json  ->  fetch_firmware.py  ->  a local corpus
                            ->  analyse_firmware.py  ->  firmware-measurements.json

    uv run python scripts/fetch_firmware.py --into nocommit/firmware
    uv run python scripts/analyse_firmware.py --corpus nocommit/firmware

Each image lands where the analyser reads it: Bluetooth images in `bt-bins/`,
MCU images in `mcu_<chip>/`, the chip being the Bluetooth chip of the light
the image is for. A download is checked against `firmware-measurements.json`'s
SHA-256 where that image was measured -- which is what lets you confirm you
have the same bytes the analysis used, without anyone shipping the bytes --
and otherwise against the catalogue's `fileSizeBytes`.

One measured image, `EC7B` (AD00-02), is not served by the firmware API and
cannot be fetched.

This is a maintenance script: it needs the network and pulls roughly 25 MB, so
it is not part of the test suite.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
HERE = REPO / "ir"
COVERAGE = HERE / "firmware-coverage.json"
MEASUREMENTS = HERE / "firmware-measurements.json"
HEADERS = ["AppName: GodoxLight", "AppVersion: 4.1.0", "SystemInfo: Android15"]


CHIPS = ("LK8728B", "LK8720", "LK8620")


@dataclass(frozen=True)
class Target:
    """One image to fetch: where it goes under the corpus root, and how to check it."""

    path: str
    url: str
    size: int | None
    sha256: str | None


def _download(url: str, target: Path) -> bytes:
    target.parent.mkdir(parents=True, exist_ok=True)
    cmd = ["curl", "-sSL", "--max-time", "180"]
    for header in HEADERS:
        cmd += ["-H", header]
    cmd += ["-o", str(target), url]
    subprocess.run(cmd, check=True)
    return target.read_bytes()


def _chip(firmware_name: str) -> str:
    return next((c for c in CHIPS if c in firmware_name), "unknown")


def plan(coverage: dict, measurements: dict) -> list[Target]:
    """Every image the catalogue serves, at the path analyse_firmware.py reads.

    The analyser takes an MCU image's chip from its ``mcu_<chip>/`` directory,
    and the MCU catalogue does not record it -- but each Bluetooth image lists
    the radioIds it serves, and an MCU image belongs with its light's Bluetooth
    chip. An image already measured keeps its measured path, since the
    measurements key the digests by it and some local names predate the API's
    current ``equipmentName``.
    """
    measured_bt = {e["file"].split("/")[-1]: e for e in measurements.get("bt", [])}
    measured_mcu = {e["radioId"]: e for e in measurements.get("mcu", [])}
    chip_of: dict[str, str] = {}
    targets = []
    for entry in coverage.get("bluetooth", []):
        name = entry["firmwareName"]
        for radio_id in entry.get("supportRadioIds", []):
            chip_of[radio_id] = _chip(name)
        known = measured_bt.get(name, {})
        targets.append(
            Target(
                known.get("file", f"bt-bins/{name}"),
                entry["downloadURL"],
                entry.get("fileSizeBytes"),
                known.get("sha256"),
            )
        )
    for entry in coverage.get("mcu", []):
        radio_id = entry.get("radioId") or "0000"
        known = measured_mcu.get(radio_id)
        if known:
            path = known["file"]
        else:
            product = re.sub(r"[\s/]+", "_", entry.get("equipmentName") or "unknown")
            path = f"mcu_{chip_of.get(radio_id, 'unknown').lower()}/{radio_id}_{product}.bin"
        targets.append(
            Target(
                path,
                entry["downloadURL"],
                entry.get("fileSizeBytes"),
                known.get("sha256") if known else None,
            )
        )
    return targets


def problem(data: bytes, target: Target) -> str | None:
    """Why downloaded bytes are not the image expected, or None.

    A measured digest is the authority where there is one: the API's
    ``fileSizeBytes`` is not always the size of the file it serves (``007E``,
    recorded in docs/firmware/mcu-families.json).
    """
    if target.sha256:
        actual = hashlib.sha256(data).hexdigest()
        if actual != target.sha256:
            return f"DIGEST MISMATCH: {actual[:16]}… != {target.sha256[:16]}…"
        return None
    if target.size and len(data) != target.size:
        return f"SIZE MISMATCH: got {len(data)}, expected {target.size}"
    return None


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument(
        "--into",
        type=Path,
        default=Path("nocommit/firmware"),
        help="corpus root; images land in bt-bins/ and mcu_<chip>/ beneath it",
    )
    ap.add_argument("--force", action="store_true", help="re-download existing files")
    args = ap.parse_args()

    if not COVERAGE.exists():
        sys.exit(f"{COVERAGE} missing -- run scripts/refresh_catalogues.py first")
    coverage = json.loads(COVERAGE.read_text())
    measurements = json.loads(MEASUREMENTS.read_text()) if MEASUREMENTS.exists() else {}

    ok = skipped = bad = 0
    for target in plan(coverage, measurements):
        path = args.into / target.path
        if path.exists() and not args.force:
            skipped += 1
            continue
        try:
            data = _download(target.url, path)
        except subprocess.CalledProcessError as err:
            print(f"  FAILED {target.path}: {err}")
            bad += 1
            continue
        reason = problem(data, target)
        if reason:
            print(f"  {target.path}: {reason}")
            bad += 1
            continue
        ok += 1

    print(f"downloaded {ok}, already present {skipped}, problems {bad}")
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
