"""Run a command with its own empty temp folder and fail if it leaves anything in it.

    python scripts/tools/temp_leak_guard.py [--ignore GLOB ...] -- <command> [args...]

The command runs with ``TEMP``, ``TMP`` and ``TMPDIR`` pointing at a fresh folder
under the system temp folder, so everything a test run creates there is its own.
When the command ends, any entry still in that folder is a leak: a test or a
conftest helper that made a temp folder and never removed it, which piles up in
the real temp folder one gate run at a time. The guard names each entry, then
removes its own folder.

``pytest-of-*`` (pytest's own per-user base folder, kept by design for its last
runs) is ignored by default.

Exit codes: the command's own non-zero exit when it failed; 0 when it passed and
left nothing; 1 when it passed but left entries; 3 when the guard could not be
confirmed (no command, the folder could not be made, listed or removed) — never
a pass.
"""

from __future__ import annotations

import argparse
import fnmatch
import logging
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path

EXIT_LEAK = 1
EXIT_UNKNOWN = 3
DEFAULT_IGNORE = ("pytest-of-*",)
# A run is minutes long; the cap stops a hung command from hanging the gate for ever.
RUN_TIMEOUT_S = 3 * 60 * 60
REMOVE_ATTEMPTS = 5

log = logging.getLogger("temp_leak_guard")


def _clear_readonly(func, path, _exc) -> None:
    """``rmtree`` error hook: drop the read-only bit Windows refuses to delete past, then retry."""
    os.chmod(path, stat.S_IWRITE)
    func(path)


def remove_tree(path: Path) -> bool:
    """Remove ``path``; a handle another process still holds gets a few short retries. False when it stays."""
    for attempt in range(REMOVE_ATTEMPTS):
        try:
            if sys.version_info >= (3, 12):
                shutil.rmtree(path, onexc=_clear_readonly)
            else:
                shutil.rmtree(path, onerror=_clear_readonly)
        except OSError:
            time.sleep(0.5 * (attempt + 1))
        if not path.exists():
            return True
    return False


def leftovers(root: Path, ignore: tuple[str, ...]) -> list[str]:
    """Names directly under ``root`` that no ``ignore`` glob covers, sorted."""
    return sorted(
        entry.name for entry in root.iterdir()
        if not any(fnmatch.fnmatch(entry.name, pattern) for pattern in ignore)
    )


def run(command: list[str], ignore: tuple[str, ...]) -> int:
    if not command:
        log.error("❌ NOT CONFIRMED: no command to run (usage: temp_leak_guard.py -- <command> ...)")
        return EXIT_UNKNOWN
    try:
        root = Path(tempfile.mkdtemp(prefix="temp-leak-guard-"))
    except OSError as exc:
        log.error("❌ NOT CONFIRMED: could not make the isolated temp folder (%s)", exc)
        return EXIT_UNKNOWN
    env = {**os.environ, "TEMP": str(root), "TMP": str(root), "TMPDIR": str(root)}
    try:
        try:
            # no-window-exempt: the command streams into the gate's own console, which a windowless child would not share
            result = subprocess.run(command, env=env, check=False, timeout=RUN_TIMEOUT_S)  # noqa: S603
        except (OSError, subprocess.TimeoutExpired) as exc:
            log.error("❌ NOT CONFIRMED: the command did not finish (%s)", exc)
            return EXIT_UNKNOWN
        try:
            leaked = leftovers(root, ignore)
        except OSError as exc:
            log.error("❌ NOT CONFIRMED: could not list the isolated temp folder (%s)", exc)
            return EXIT_UNKNOWN
        if result.returncode != 0:
            return result.returncode
        if leaked:
            log.error("❌ the command left %d entr%s in its temp folder:", len(leaked), "y" if len(leaked) == 1 else "ies")
            for name in leaked:
                log.error("   %s", name)
            return EXIT_LEAK
        log.info("✅ no temp entry left behind")
        return 0
    finally:
        if not remove_tree(root):
            log.warning("⚠️ could not remove the guard's own temp folder %s", root)


def main(argv: list[str] | None = None) -> int:
    # Status lines carry emoji; a cp1252 pipe (a gate capturing without PYTHONUTF8) would crash instead of giving a verdict.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    logging.basicConfig(level=logging.INFO, format="%(message)s", stream=sys.stdout)
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--ignore", action="append", default=[], metavar="GLOB",
                        help="a top-level entry name to leave out of the check (repeatable; pytest-of-* is always ignored)")
    parser.add_argument("command", nargs=argparse.REMAINDER, help="-- <command> [args...]")
    args = parser.parse_args(argv)
    command = args.command[1:] if args.command[:1] == ["--"] else args.command
    return run(command, (*DEFAULT_IGNORE, *args.ignore))


if __name__ == "__main__":
    sys.exit(main())
