"""The canonical protocol description must agree with the builders byte for byte.

``src/godox_mesh_bt/protocol_spec.json`` describes every frame from a closed
vocabulary (frame kinds, field encodings, catalogue selectors). This file holds
the one interpreter of that vocabulary and checks that, for a spread of inputs
covering every variant, what the spec says is exactly what the library sends.
Until the builders read the spec themselves, this is what keeps the two from
drifting.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from godox_mesh_bt import protocol as P
from godox_mesh_bt.crypto import checksum

SPEC = json.loads((Path(P.__file__).parent / "protocol_spec.json").read_text())


def _int(v) -> int:
    return int(v, 16) if isinstance(v, str) else int(v)


def _encode(encoding: str, value, field: dict, ctx: dict) -> bytes:
    if encoding == "percent":
        return bytes([P.split_brightness(value)[0]])
    if encoding == "tenths":
        return bytes([P.split_brightness(value)[1]])
    if encoding == "int_percent":
        return bytes([int(value)])
    if encoding == "u8":
        return bytes([value & 0xFF])
    if encoding == "u16be":
        return int(value).to_bytes(2, "big")
    if encoding == "u16le":
        return int(value).to_bytes(2, "little")
    if encoding == "kelvin_div100":
        return bytes([value // 100])
    if encoding == "gm_plus50":
        return bytes([(value + 50) & 0xFF])
    if encoding == "gm_if_tint":
        return bytes([(value & 0xFF) if ctx["has_tint"] else 0])
    if encoding == "curve_or_ff":
        return bytes([value if 0 <= value < 4 else 0xFF])
    if encoding == "xy_u16be":
        return int(round(value * P.XY_SCALE)).to_bytes(2, "big")
    if encoding == "const":
        return bytes([_int(field["value"])])
    if encoding == "fx_v3_params":
        out = bytearray()
        names = SPEC["fx_v3"][str(ctx["symbol"])][1]
        for name in names:
            v = value[name]
            if name == "option_value" and "option" in names:
                out += int(v).to_bytes(2, "big") if value["option"] == 1 else bytes([v & 0xFF, 0xFF])
            else:
                out.append(v & 0xFF)
        return bytes(out)
    raise AssertionError(f"encoding {encoding!r} is not in the vocabulary")


def _variant(command: str, key) -> dict:
    spec = SPEC["commands"][command]
    if "variants" not in spec:
        return spec
    variants = spec["variants"]
    if str(key) in variants:
        return variants[str(key)]
    plus = [k for k in variants if k.endswith("+") and int(key) >= int(k[:-1])]
    assert plus, f"{command}: no variant for {key}"
    return variants[plus[0]]


def encode(command: str, values: dict, *, select=None, **ctx) -> bytes:
    variant = _variant(command, select)
    sub = _int(variant["sub"])
    if variant["frame"] == "V2":
        frame = bytearray([sub] + [0xFF] * 6)
        for field in variant["fields"]:
            value = values.get(field.get("name"))
            if field.get("from") == "fx_v3":
                value = SPEC["fx_v3"][str(ctx["symbol"])][0]
            data = _encode(field["encoding"], value, field, ctx)
            frame[field["at"]:field["at"] + len(data)] = data
        return bytes(frame) + bytes([checksum(bytes(frame))])
    body = bytearray()
    for field in variant["fields"]:
        value = values.get(field.get("name"))
        if field.get("from") == "fx_v3":
            value = SPEC["fx_v3"][str(ctx["symbol"])][0]
        body += _encode(field["encoding"], value, field, ctx)
    head = bytes([sub, len(body) + 3]) + body
    return head + bytes([checksum(head)])


def test_every_sub_command_matches_the_library_constant() -> None:
    constants = {
        "cct": P.SUB_SET_CCT, "hsi": P.SUB_HSI, "rgbw": P.SUB_RGBW, "xy": P.SUB_XY,
        "fan": P.SUB_FAN, "power": P.SUB_POWER, "status": P.SUB_STATUS_REQUEST,
    }
    for name, sub in constants.items():
        assert _int(SPEC["commands"][name]["sub"]) == sub, name
    assert _int(_variant("effect", 0)["sub"]) == P.SUB_EFFECT
    assert _int(_variant("effect", 1)["sub"]) == P.SUB_FX_PARAMS
    assert _int(_variant("gel", 0)["sub"]) == P.SUB_COLOR_CHIP
    assert _int(_variant("gel", 2)["sub"]) == P.SUB_COLOR_CHIP_EX


def test_every_encoding_used_is_in_the_vocabulary() -> None:
    def fields(spec):
        if "variants" in spec:
            return [f for v in spec["variants"].values() for f in v["fields"]]
        return spec["fields"]

    used = {f["encoding"] for c in SPEC["commands"].values() for f in fields(c)}
    assert used <= set(SPEC["encodings"])


def test_the_effect_table_matches_the_library() -> None:
    entries = {int(k): v for k, v in SPEC["fx_v3"].items() if k != "_note"}
    assert {k: (v[0], tuple(v[1])) for k, v in entries.items()} == P.FX_V3
    for name, value in SPEC["fx_v3_defaults"].items():
        assert P.FX_V3_DEFAULTS[name] == value, name
    # The optional third element: the effects whose app model class starts elsewhere.
    assert {k: v[2] for k, v in entries.items() if len(v) > 2} == P.FX_V3_EFFECT_DEFAULTS


@pytest.mark.parametrize("brightness", [0, 1, 37.4, 50, 99.9, 100])
@pytest.mark.parametrize("gm,has_tint,curve", [(0, False, 0), (-30, True, 2), (45, True, 7)])
def test_cct(brightness, gm, has_tint, curve) -> None:
    assert P.build_cct_command(brightness, 4300, gm=gm, supports_gm=has_tint, circle=curve) == encode(
        "cct", {"brightness": brightness, "kelvin": 4300, "gm": gm, "curve": curve}, has_tint=has_tint
    )


@pytest.mark.parametrize("hue", [0, 200, 359])
def test_hsi(hue) -> None:
    assert P.build_hsi_command(42.5, hue, 80, mode=1) == encode(
        "hsi", {"brightness": 42.5, "hue": hue, "saturation": 80, "mode": 1}
    )


def test_rgbw() -> None:
    assert P.build_rgbw_command(60, 10, 20, 30, 40) == encode(
        "rgbw", {"brightness": 60, "red": 10, "green": 20, "blue": 30, "white": 40}
    )


def test_rgb_wide_and_eight_bit() -> None:
    values = {"brightness": 70.2, "rgb_type": 1, "red": 900, "green": 5, "blue": 1000,
              "extra1": 1, "extra2": 2, "extra3": 3}
    assert P.build_rgb_wide_command(70.2, 900, 5, 1000, rgb_type=1, extra=(1, 2, 3)) == encode(
        "rgb", values, select=1)
    values.update(red=200, green=5, blue=255)
    assert P.build_rgb_ex_command(70.2, 200, 5, 255, rgb_type=1, extra=(1, 2, 3)) == encode(
        "rgb", values, select=0)


def test_xy() -> None:
    assert P.build_xy_command(33.3, 0.3127, 0.329) == encode(
        "xy", {"brightness": 33.3, "x": 0.3127, "y": 0.329})


@pytest.mark.parametrize("symbol,speed", [(1, 0), (3, 2), (8, 0)])
def test_effect_older_frame(symbol, speed) -> None:
    assert P.build_fx_command(symbol, 44, speed=speed, effect_version=0) == encode(
        "effect", {"brightness": 44, "symbol": symbol, "speed": speed}, select=0)


@pytest.mark.parametrize("symbol", sorted(P.FX_V3))
def test_effect_newer_frame(symbol) -> None:
    names = P.FX_V3[symbol][1]
    params = dict(P.FX_V3_DEFAULTS)
    if "option" in names:
        params["option"] = 1
        params["option_value"] = 300  # a hue, two bytes
    wanted = {k: params[k] for k in names}
    assert P.build_fx_command(symbol, 55.5, effect_version=1, **wanted) == encode(
        "effect", {"brightness": 55.5, "params": params}, select=1, symbol=symbol)


@pytest.mark.parametrize("version", [0, 1, 2, 3])
def test_gel(version) -> None:
    values = {"brightness": 50, "brand": 1, "number": 212, "temp_mode": 0,
              "saturation": 3, "hue": 4, "sub_brand": 2}
    assert P.build_color_chip_command(
        50, brand=1, number=212, version=version, saturation=3, hue=4, sub_brand=2
    ) == encode("gel", values, select=version)


@pytest.mark.parametrize("off", [0, 1])
def test_power_fan_status(off) -> None:
    assert P.build_v2_command(P.SUB_POWER, 0xFF, bytes([off])) == encode("power", {"off": off})
    assert P.build_fan_command(2) == encode("fan", {"mode": 2})
    for record in (P.SUB_STATUS_CCT, P.RECORD_CURRENT, P.SUB_STATUS_EFFECT):
        assert P.build_status_request(record=record) == encode(
            "status", {"request": 1, "record": record})


def test_protocol_doc_tables_match_the_spec() -> None:
    import importlib.util
    import sys

    path = Path(__file__).resolve().parents[1] / "scripts" / "generate_protocol_tables.py"
    spec = importlib.util.spec_from_file_location("generate_protocol_tables", path)
    assert spec and spec.loader
    gen = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = gen
    spec.loader.exec_module(gen)
    assert gen.rendered_document("", SPEC) == gen.DOC.read_text(), (
        "docs/consolidated/commands.md is stale: run `uv run python scripts/generate_protocol_tables.py`"
    )


def _named(section: dict, key: str) -> list[str]:
    return [name for k, entry in section.items() if not k.startswith("_") for name in entry.get(key, [])]


def test_the_spec_names_every_builder_and_parser_exactly_once() -> None:
    """The spec is the one index of the protocol surface: every build_*/parse_*
    in protocol.py is some command's builder, a surface entry, or a reply parser."""
    import inspect
    from collections import Counter

    defined = {
        name for name, obj in inspect.getmembers(P, inspect.isfunction)
        if obj.__module__ == P.__name__ and name.startswith(("build_", "parse_"))
    }
    named = (
        _named(SPEC["commands"], "builders")
        + _named(SPEC["surface"], "builders")
        + _named(SPEC["replies"], "parsers")
    )
    twice = [name for name, n in Counter(named).items() if n > 1]
    assert not twice, twice
    assert set(named) == defined, {"unnamed": sorted(defined - set(named)), "unknown": sorted(set(named) - defined)}


def test_every_surface_entry_points_at_a_document_that_resolves() -> None:
    import importlib.util
    import sys

    repo = Path(__file__).resolve().parents[1]
    spec = importlib.util.spec_from_file_location("markers", repo / "scripts" / "markers.py")
    assert spec is not None and spec.loader is not None
    markers = importlib.util.module_from_spec(spec)
    sys.modules.setdefault("markers", markers)
    spec.loader.exec_module(markers)
    bad = []
    for key, entry in SPEC["surface"].items():
        if key.startswith("_"):
            continue
        text, what = markers.resolve(repo, entry["described_in"])
        if text is None:
            bad.append(f"{key}: {what}")
    assert not bad, bad


_SAMPLES = {"percent": 50, "tenths": 50, "int_percent": 50, "u8": 1, "u16be": 300, "u16le": 300,
            "kelvin_div100": 5600, "gm_plus50": 0, "gm_if_tint": 0, "curve_or_ff": 0, "xy_u16be": 0.3}


def _generator():
    import importlib.util
    import sys

    path = Path(__file__).resolve().parents[1] / "scripts" / "generate_protocol_tables.py"
    spec = importlib.util.spec_from_file_location("generate_protocol_tables", path)
    assert spec and spec.loader
    gen = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = gen
    spec.loader.exec_module(gen)
    return gen


def test_printed_byte_positions_are_where_the_encoder_puts_each_field() -> None:
    """commands.md prints a byte position per field; it must be where encode() writes it."""
    gen = _generator()
    for name, command in SPEC["commands"].items():
        for key, variant in (command.get("variants") or {"": command}).items():
            offsets = gen.field_offsets(variant["frame"], variant["fields"])
            position = 0
            for field, (start, width) in zip(variant["fields"], offsets):
                where = f"{name} {key} {field.get('name', field['encoding'])}"
                if field["encoding"] == "fx_v3_params":
                    assert width is None and field is variant["fields"][-1], where
                    continue
                if field.get("from") == "fx_v3":
                    size = 1
                else:
                    size = len(_encode(field["encoding"], _SAMPLES.get(field["encoding"]), field, {"has_tint": True}))
                assert width == size, where
                if variant["frame"] == "V2":
                    assert start == field["at"], where
                else:
                    assert start == position, where
                    position += size


def test_a_field_after_a_two_byte_field_is_printed_after_both_bytes() -> None:
    doc = _generator().DOC.read_text()
    assert "| body 4–5 | number | `u16be` |" in doc
    assert "| body 6 | saturation |" in doc


def test_a_builder_nothing_calls_is_marked_on_the_page() -> None:
    doc = _generator().DOC.read_text()
    assert "`build_rgb_ex_command` (no controller method calls it)" in doc


def _controller_methods():
    import ast

    tree = ast.parse((Path(P.__file__).parent / "controller.py").read_text())
    cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "GodoxController")
    return {n.name: n for n in cls.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}


def test_sent_by_is_what_the_controller_sends() -> None:
    """``sent_by`` overrides the call graph for a command built by a generic
    builder (power on ``build_v2_command``); it must name exactly the controller
    methods that send that sub-command."""
    import ast

    for kind, command in SPEC["commands"].items():
        if "sent_by" not in command:
            continue
        sub = _int(command["sub"])
        sending = set()
        for name, fn in _controller_methods().items():
            for n in ast.walk(fn):
                if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) \
                        and n.func.attr in {"send_v2_command", "send_v2_command_raw"} and n.args:
                    first = n.args[0]
                    if (isinstance(first, ast.Constant) and first.value == sub) or \
                            (isinstance(first, ast.Name) and getattr(P, first.id, None) == sub):
                        sending.add(f"GodoxController.{name}")
                elif isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id == "build_v2_command" \
                        and n.args and isinstance(n.args[0], ast.Constant) and n.args[0].value == sub:
                    sending.add(f"GodoxController.{name}")
        assert sending == set(command["sent_by"]), kind


def test_requested_by_is_called_by_the_controller() -> None:
    import ast

    called = {n.id for fn in _controller_methods().values() for n in ast.walk(fn) if isinstance(n, ast.Name)}
    for key, reply in SPEC["replies"].items():
        if key.startswith("_"):
            continue
        for builder in reply.get("requested_by", []):
            assert builder in called, f"{key}: no controller method calls {builder}"
            assert hasattr(P, builder), f"{key}: {builder} is not a library function"


def test_sent_through_names_builders_that_call_the_surface_builder() -> None:
    """``sent_through`` lets the trace reach a surface builder that only another
    builder calls (the colour-block effects, through ``build_fx_command``)."""
    import ast
    import inspect

    for key, entry in SPEC["surface"].items():
        if key.startswith("_") or "sent_through" not in entry:
            continue
        for via in entry["sent_through"]:
            tree = ast.parse(inspect.getsource(getattr(P, via)))
            called = {n.func.id for n in ast.walk(tree)
                      if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)}
            assert set(entry["builders"]) & called, (key, via)
