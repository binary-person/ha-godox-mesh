"""fetch_firmware.py must lay out the corpus the way analyse_firmware.py reads it.

The analyser takes an MCU image's chip from its ``mcu_<chip>/`` directory and
its radioId from the file name, and the committed measurements key each image
by that path. So the fetcher has to put every image at the path the
measurements already record -- otherwise a re-fetched corpus re-analyses into
different paths and loses its digest checks.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location(
    "fetch_firmware", REPO / "scripts" / "fetch_firmware.py"
)
assert _spec and _spec.loader
fetch = importlib.util.module_from_spec(_spec)
sys.modules["fetch_firmware"] = fetch
_spec.loader.exec_module(fetch)

COVERAGE = json.loads((REPO / "ir" / "firmware-coverage.json").read_text())
MEASUREMENTS = json.loads((REPO / "ir" / "firmware-measurements.json").read_text())


def test_every_measured_image_is_fetched_to_its_measured_path() -> None:
    planned = {t.path for t in fetch.plan(COVERAGE, MEASUREMENTS)}
    fetchable = {e["radioId"] for e in COVERAGE["mcu"]}
    measured = {e["file"] for e in MEASUREMENTS["bt"]} | {
        e["file"] for e in MEASUREMENTS["mcu"] if e["radioId"] in fetchable
    }
    assert measured <= planned, sorted(measured - planned)


def test_an_unmeasured_mcu_image_goes_under_its_bluetooth_chip() -> None:
    coverage = {
        "bluetooth": [
            {
                "firmwareName": "LK8720_MESH_GD_v000066.bin",
                "downloadURL": "u",
                "supportRadioIds": ["00B5"],
            }
        ],
        "mcu": [{"radioId": "00B5", "equipmentName": "SL300 RF", "downloadURL": "v"}],
    }
    (mcu,) = [t for t in fetch.plan(coverage, {}) if t.url == "v"]
    assert mcu.path == "mcu_lk8720/00B5_SL300_RF.bin"


def test_an_image_no_bluetooth_image_lists_is_kept_apart() -> None:
    coverage = {"bluetooth": [], "mcu": [{"radioId": "00C9", "equipmentName": "X", "downloadURL": "v"}]}
    (mcu,) = fetch.plan(coverage, {})
    assert mcu.path == "mcu_unknown/00C9_X.bin"


def test_a_measured_digest_outranks_the_catalogue_size() -> None:
    """The API's size for 007E is wrong; the digest is what identifies the bytes."""
    data = b"served bytes"
    target = fetch.Target("f.bin", "u", size=3, sha256=hashlib.sha256(data).hexdigest())
    assert fetch.problem(data, target) is None
    assert fetch.problem(b"other", target).startswith("DIGEST MISMATCH")


def test_without_a_digest_the_size_is_checked() -> None:
    target = fetch.Target("f.bin", "u", size=3, sha256=None)
    assert fetch.problem(b"abc", target) is None
    assert fetch.problem(b"abcd", target).startswith("SIZE MISMATCH")
