"""The temp-leak guard fails a command that leaves an entry in its isolated temp folder."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

GUARD = Path(__file__).resolve().parents[2] / "scripts" / "tools" / "temp_leak_guard.py"
NO_WINDOW = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0


def run_guard(child_code: str, *guard_args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-I", str(GUARD), *guard_args, "--", sys.executable, "-I", "-c", child_code],
        capture_output=True, text=True, encoding="utf-8", timeout=60, creationflags=NO_WINDOW,
    )


def test_a_command_that_cleans_up_passes() -> None:
    child = "import tempfile, shutil; shutil.rmtree(tempfile.mkdtemp(prefix='tidy-'))"
    result = run_guard(child)
    assert result.returncode == 0, result.stdout


def test_a_leaked_folder_is_named_and_fails() -> None:
    result = run_guard("import tempfile; tempfile.mkdtemp(prefix='leaky-')")
    assert result.returncode == 1
    assert "leaky-" in result.stdout


def test_a_leaked_file_fails_too() -> None:
    result = run_guard("import tempfile; tempfile.mkstemp(prefix='stray-')")
    assert result.returncode == 1
    assert "stray-" in result.stdout


def test_pytest_base_folder_is_ignored() -> None:
    result = run_guard("import tempfile, os; os.mkdir(os.path.join(tempfile.gettempdir(), 'pytest-of-someone'))")
    assert result.returncode == 0, result.stdout


def test_an_ignore_glob_exempts_an_entry() -> None:
    result = run_guard("import tempfile; tempfile.mkdtemp(prefix='tool-cache-')", "--ignore", "tool-cache-*")
    assert result.returncode == 0, result.stdout


def test_a_failing_command_keeps_its_own_exit_code() -> None:
    result = run_guard("import sys; sys.exit(7)")
    assert result.returncode == 7


def test_no_command_is_not_a_pass() -> None:
    result = subprocess.run(
        [sys.executable, "-I", str(GUARD)], capture_output=True, text=True, encoding="utf-8",
        timeout=60, creationflags=NO_WINDOW,
    )
    assert result.returncode == 3


@pytest.mark.parametrize("variable", ["TEMP", "TMP", "TMPDIR"])
def test_the_command_sees_an_isolated_folder(variable: str) -> None:
    child = f"import os, sys; sys.exit(0 if 'temp-leak-guard-' in os.environ['{variable}'] else 9)"
    assert run_guard(child).returncode == 0
