"""`ir/product-catalogue.json` must carry the per-model fields the vendor app uses.

The catalogue is a filtered copy of Godox's product API. A first cut of the
filter kept only what the integration read at the time and dropped the fields
that decide, in the vendor app, which More-settings controls a model gets and
which codes it sends (``electricControl``, ``dimmingCurveMode``, ...). These
tests pin that the committed file carries them.

Two kinds of check:

- against the raw API response in ``nocommit/api/`` -- skipped when it is not
  present, which is always the case in CI, since it is not redistributable;
- against the committed file alone, using relationships that hold in the
  current snapshot (checked before being asserted, not assumed).
"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
CATALOGUE = REPO / "ir" / "product-catalogue.json"
CAPABILITIES = REPO / "custom_components" / "godox_mesh" / "ir" / "capabilities.json"
RAW_DIR = REPO / "nocommit" / "api"
RAW = RAW_DIR / "product_live.json"

#: Kept exactly as the API returns them.
VERBATIM = (
    "category",
    "type",
    "dimmingCurve",
    "dimmingCurveMode",
    "fanGear",
    "fanSpeedModes",
    "accessorySupport",
    "attachmentSupport",
    "powerShow",
    "powerType",
    "batteryType",
    "batteryReturnType",
    "lightType",
    "gmVersion",
    "paVersion",
    "knowledActive",
    "hasBtFirmware",
    "hasMcuFirmware",
)
#: Lists of {code, name*} options: kept as {code, nameEn}.
OPTIONS = ("controlMode", "frequency", "smoothness")
#: Keys dropped from each ``electricControl`` entry: image URLs and a database id.
ELECTRIC_CONTROL_NOISE = ("productImage", "iconUrl", "id")
#: Top-level fields that must never reach the committed file.
NOISE = ("id", "productImage", "remarks", "created", "createdBy", "updated", "updateBy")


def _products(path: Path) -> dict[str, dict]:
    data = json.loads(path.read_text())
    entries = data.get("products") or data.get("data") or data
    return {p["radioId"].upper(): p for p in entries if p.get("radioId")}


@pytest.fixture(scope="module")
def committed() -> dict[str, dict]:
    return _products(CATALOGUE)


# --- against the raw response ------------------------------------------------

needs_raw = pytest.mark.skipif(not RAW.exists(), reason="raw product API response not present")


@pytest.fixture(scope="module")
def raw() -> dict[str, dict]:
    return _products(RAW)


@needs_raw
@pytest.mark.parametrize("field", VERBATIM)
def test_verbatim_fields_match_the_raw_response(field, raw, committed) -> None:
    assert set(committed) == set(raw)
    wrong = [
        rid
        for rid, product in raw.items()
        if field in product
        and (field not in committed[rid] or committed[rid][field] != product[field])
    ]
    assert not wrong, f"{field} missing or altered for {wrong[:10]}"
    extra = [rid for rid, p in committed.items() if field in p and field not in raw[rid]]
    assert not extra, f"{field} present in the catalogue but not the raw response: {extra}"


@needs_raw
@pytest.mark.parametrize("field", OPTIONS)
def test_option_lists_keep_code_and_english_name(field, raw, committed) -> None:
    for rid, product in raw.items():
        if field not in product:
            assert field not in committed[rid]
            continue
        expected = (
            [{"code": o.get("code"), "nameEn": o.get("nameEn")} for o in product[field]]
            if isinstance(product[field], list)
            else product[field]
        )
        assert committed[rid][field] == expected, rid


@needs_raw
def test_electric_control_keeps_everything_but_images_and_ids(raw, committed) -> None:
    carrying = [rid for rid, p in raw.items() if p.get("electricControl")]
    assert len(carrying) == 13
    for rid, product in raw.items():
        if "electricControl" not in product:
            assert "electricControl" not in committed[rid]
            continue
        expected = (
            [
                {k: v for k, v in e.items() if k not in ELECTRIC_CONTROL_NOISE}
                for e in product["electricControl"]
            ]
            if isinstance(product["electricControl"], list)
            else product["electricControl"]
        )
        assert committed[rid]["electricControl"] == expected, rid


@needs_raw
def test_distil_reproduces_the_committed_catalogue(tmp_path, monkeypatch) -> None:
    """A regeneration check: the committed file is exactly what the script writes."""
    spec = importlib.util.spec_from_file_location(
        "refresh_catalogues", REPO / "scripts" / "refresh_catalogues.py"
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, "HERE", tmp_path)
    module.distill(RAW_DIR)
    for name in ("product-catalogue.json", "firmware-coverage.json", "color-chips.json"):
        assert (tmp_path / name).read_text() == (REPO / "ir" / name).read_text(), (
            f"ir/{name} is stale: run `uv run python scripts/refresh_catalogues.py --distill`"
        )


# --- against the committed file alone -----------------------------------------


def test_no_noise_fields(committed) -> None:
    leaked = {f for p in committed.values() for f in NOISE if f in p}
    assert not leaked
    leaked_nested = {
        k
        for p in committed.values()
        for e in (p.get("electricControl") or [])
        for k in ELECTRIC_CONTROL_NOISE
        if k in e
    }
    assert not leaked_nested


def test_every_light_carries_the_more_settings_fields(committed) -> None:
    """The 218 light entries (those with ``modeType``) all carry every field."""
    lights = [p for p in committed.values() if "modeType" in p]
    assert len(lights) == 218
    # ``type`` is the exception: the API sends it only on the 8 accessories.
    for field in (*(f for f in VERBATIM if f != "type"), *OPTIONS, "electricControl"):
        missing = [p["radioId"] for p in lights if field not in p]
        assert not missing, f"{field} missing for {missing[:10]}"


def test_counts_of_models_using_each_setting(committed) -> None:
    def count(pred) -> int:
        return sum(1 for p in committed.values() if pred(p))

    assert count(lambda p: p.get("electricControl")) == 13
    assert count(lambda p: p.get("dimmingCurveMode") == 1) == 86
    assert count(lambda p: p.get("fanSpeedModes")) == 84
    assert count(lambda p: p.get("controlMode")) == 11
    assert count(lambda p: p.get("frequency")) == 11
    assert count(lambda p: p.get("smoothness")) == 13


def test_electric_control_goes_with_accessory_support_and_mode_17(committed) -> None:
    """In this snapshot the three always agree; a refresh that breaks it should be looked at."""
    for p in committed.values():
        if "modeType" not in p:
            continue
        has = bool(p["electricControl"])
        assert has == bool(p["accessorySupport"]), p["radioId"]
        assert has == ("17" in (p["modeType"] or [])), p["radioId"]


def test_electric_control_names_catalogued_accessories(committed) -> None:
    for p in committed.values():
        for entry in p.get("electricControl") or []:
            target = committed.get(entry["radioId"].upper())
            assert target is not None, entry
            assert target["category"] == entry["category"], entry
            assert target["category"] != 0  # not a light


def test_dimming_curve_flag_matches_its_mode(committed) -> None:
    for p in committed.values():
        if "dimmingCurveMode" in p:
            assert p["dimmingCurve"] == (p["dimmingCurveMode"] == 1), p["radioId"]


def test_fan_capability_is_exactly_the_models_with_fan_speed_modes(committed) -> None:
    capabilities = {
        k: v for k, v in json.loads(CAPABILITIES.read_text()).items() if not k.startswith("_")
    }
    assert capabilities
    for rid, entry in capabilities.items():
        assert bool(entry["fan_modes"]) == bool(committed[rid].get("fanSpeedModes")), rid


def test_mcu_coverage_is_the_union_of_both_sweeps() -> None:
    """The catalogue-driven sweep reaches two-byte radioIds (EC7B) that the
    0000-00FF sweep cannot; the dedicated sweep reaches 00C9. Both are served."""
    coverage = json.loads((REPO / "ir" / "firmware-coverage.json").read_text())
    ids = {e["radioId"] for e in coverage["mcu"]}
    assert {"EC7B", "00C9"} <= ids
