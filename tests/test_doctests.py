"""Every docstring example in the library runs, so a stale one fails the suite."""

from __future__ import annotations

import doctest
import importlib
import pkgutil

import pytest

import godox_mesh_bt

MODULES = sorted(
    info.name
    for info in pkgutil.walk_packages(godox_mesh_bt.__path__, prefix="godox_mesh_bt.")
)


@pytest.mark.parametrize("name", MODULES)
def test_docstring_examples(name: str) -> None:
    result = doctest.testmod(importlib.import_module(name), optionflags=doctest.ELLIPSIS)
    assert result.failed == 0, f"{result.failed} doctest(s) failed in {name}"
