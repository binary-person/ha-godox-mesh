"""The per-model table and the standing page must match a render of ir/models.json."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("generate_model_support", REPO / "scripts" / "generate_model_support.py")
assert _spec and _spec.loader
gen = importlib.util.module_from_spec(_spec)
sys.modules["generate_model_support"] = gen
_spec.loader.exec_module(gen)


def test_pages_match_a_render() -> None:
    import json

    ir = json.loads(gen.IR.read_text())
    assert gen.render_models(ir) == gen.OUT.read_text(), "run `uv run python scripts/generate_model_support.py`"
    assert gen.render_standing(ir) == gen.STANDING.read_text(), "run `uv run python scripts/generate_model_support.py`"


def test_count_fences_match_the_ir() -> None:
    """Every count the prose quotes is fenced and equals ir/models.json["counts"]."""
    import json

    counts = json.loads(gen.IR.read_text())["counts"]
    for doc in gen.FENCED:
        text = doc.read_text()
        names = [m["name"] for m in gen.FENCE.finditer(text)]
        assert names, f"{doc.relative_to(REPO)} has no count fences"
        unknown = sorted(set(names) - set(counts))
        assert not unknown, f"{doc.relative_to(REPO)} fences unknown counts {unknown}"
        assert gen.rewrite_fences(text, counts) == text, (
            f"counts in {doc.relative_to(REPO)} are stale: run `uv run python scripts/generate_model_support.py`")


def test_a_stale_count_is_rewritten() -> None:
    counts = {"lights": 186, "cct_ranges": {"2800-6500": 63}}
    assert gen.rewrite_fences("x <!-- counts:lights -->180<!-- /counts --> y", counts) == \
        "x <!-- counts:lights -->186<!-- /counts --> y"
    assert "2800-6500  ×63" in gen.rewrite_fences("<!-- counts:cct_ranges -->\nold\n<!-- /counts -->", counts)
