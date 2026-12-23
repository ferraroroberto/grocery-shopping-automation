"""The gate runs the browser suite only as far as the diff reaches.

The block between the gate's ``e2e-routing`` markers runs for real under Windows
PowerShell, in a throwaway git repo holding the vendored classifier and this repo's
``.fleet.toml``. Only the stage runner and the WebKit check are stubbed: the stub
prints the pytest arguments instead of running them.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from src.no_window import NO_WINDOW

REPO_ROOT = Path(__file__).resolve().parents[3]
GATE = REPO_ROOT / "scripts" / "verify-before-ship.ps1"
POWERSHELL = (
    Path(os.environ.get("SystemRoot", "")) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
)
WHOLE_SUITE = "ARGS=tests/e2e --junitxml=.pytest_cache/e2e-junit.xml"
WEBKIT_RAN = "WEBKIT CHECK RAN"

pytestmark = [
    pytest.mark.windows_only,
    pytest.mark.skipif(sys.platform != "win32", reason="the gate is a Windows PowerShell script"),
]


def _routing_block() -> str:
    text = GATE.read_text(encoding="utf-8").replace("\r\n", "\n")
    match = re.search(r"# e2e-routing:begin\n(.*?)# e2e-routing:end", text, re.DOTALL)
    assert match, "the gate lost its e2e-routing block"
    return match.group(1)


def _git(repo: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-c", "core.hooksPath=no-hooks", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "core.autocrlf=false", *args],
        cwd=repo,
        check=True,
        capture_output=True,
        stdin=subprocess.DEVNULL,
        creationflags=NO_WINDOW,
        timeout=60,
    )


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """A repo on ``main`` with a clean tree, routed by this repo's own table."""
    root = tmp_path / "repo"
    (root / "scripts" / "tools").mkdir(parents=True)
    shutil.copy2(REPO_ROOT / "scripts" / "classify_e2e.py", root / "scripts" / "classify_e2e.py")
    shutil.copy2(REPO_ROOT / ".fleet.toml", root / ".fleet.toml")
    (root / "scripts" / "tools" / "webkit_budget_check.py").write_text(f'print("{WEBKIT_RAN}")\n', encoding="ascii")
    (root / ".gitignore").write_text("__pycache__/\n", encoding="ascii")
    _git(root, "init", "--initial-branch=main")
    _git(root, "add", "-A")
    _git(root, "commit", "-m", "base")
    return root


def _touch(repo: Path, relative: str) -> None:
    path = repo / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("changed\n", encoding="ascii")


def _route(repo: Path, *, ci: str = "") -> str:
    script = repo.parent / "route.ps1"
    script.write_text(
        '$ErrorActionPreference = "Stop"\n'
        f"$py = '{sys.executable}'\n"
        'function Invoke-Stage([string]$Name, [scriptblock]$Body) { Write-Host "STAGE=$Name"; '
        'Write-Host "ARGS=$($e2eArgs -join \' \')" }\n'
        'function Complete-Gate([int]$Code) { exit $Code }\n' + _routing_block(),
        encoding="ascii",
    )
    run = subprocess.run(
        [str(POWERSHELL), "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", str(script)],
        cwd=repo,
        env={**os.environ, "CI": ci},
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        stdin=subprocess.DEVNULL,
        creationflags=NO_WINDOW,
        timeout=120,
    )
    assert run.returncode == 0, f"{run.stdout}\n{run.stderr}"
    return run.stdout


def test_a_docs_only_change_runs_no_browser_test(repo: Path) -> None:
    _touch(repo, "docs/note.md")
    out = _route(repo)
    assert "SKIP browser suite" in out
    assert "reason: docs/" in out
    assert "STAGE=" not in out
    assert WEBKIT_RAN not in out


def test_an_app_change_runs_the_whole_suite(repo: Path) -> None:
    _touch(repo, "app/webapp/static/styles/styles.css")
    out = _route(repo)
    assert "e2e routing: full" in out
    assert "reason: app/" in out
    assert WHOLE_SUITE in out
    assert WEBKIT_RAN in out


def test_an_e2e_module_edit_runs_itself_and_keeps_the_timing_record(repo: Path) -> None:
    _touch(repo, "tests/e2e/webapp/test_home.py")
    out = _route(repo)
    assert "e2e routing: surface" in out
    assert "ARGS=tests/e2e/webapp/test_home.py" in out.splitlines()
    assert WEBKIT_RAN in out


def test_ci_runs_the_whole_suite_whatever_the_diff(repo: Path) -> None:
    _touch(repo, "docs/note.md")
    out = _route(repo, ci="true")
    assert "reason: CI always runs the full e2e suite" in out
    assert WHOLE_SUITE in out


def test_no_verdict_runs_the_whole_suite(repo: Path) -> None:
    (repo / "scripts" / "classify_e2e.py").write_text("raise SystemExit(1)\n", encoding="ascii")
    out = _route(repo)
    assert "classifier gave no verdict" in out
    assert WHOLE_SUITE in out
