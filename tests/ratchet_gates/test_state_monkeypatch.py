"""Structural check: tests never `monkeypatch.setattr` an attribute of an app's `state`.

Starlette's `State` keeps its attributes in a private dict, not in `__dict__`, so pytest 9.2's
undo finds no old value and deletes the attribute, breaking every later test in the process.
Older pytest restores it, so only a source scan catches this on every version. Assign the
attribute in a fixture and put the old value back after the `yield`.
"""

from __future__ import annotations

import ast
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent.parent


def find_state_patches(source: str, relpath: str) -> list[str]:
    """`relpath:lineno` for every `<patcher>.setattr(<x>.state, ...)` call in `source`."""
    return [
        f"{relpath}:{node.lineno}"
        for node in ast.walk(ast.parse(source, filename=relpath))
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "setattr"
        and node.args
        and isinstance(node.args[0], ast.Attribute)
        and node.args[0].attr == "state"
    ]


def test_detector_flags_a_state_attribute_only() -> None:
    source = (
        "monkeypatch.setattr(app.state, 'a', 1)\n"
        "m.setattr(client.app.state, 'b', 2)\n"
        "monkeypatch.setattr(app.state.config, 'c', 3)\n"
        "setattr(app.state, 'd', 4)\n"
    )
    assert find_state_patches(source, "t.py") == ["t.py:1", "t.py:2"]


def test_no_test_monkeypatches_app_state() -> None:
    offenses: list[str] = []
    for path in sorted((REPO_ROOT / "tests").rglob("*.py")):
        offenses += find_state_patches(path.read_text(encoding="utf-8"), path.relative_to(REPO_ROOT).as_posix())
    assert not offenses, f"monkeypatch.setattr on app.state (assign and restore in a fixture instead): {offenses}"
