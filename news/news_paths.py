"""Paths and shared constants for the news tools.

Every path that a test must be able to move is read from the environment at
call time, never at import, so a test that sets NEWS_STATE_DIR or
NEWS_NOTES_DIR after import still gets its own folder.
"""

from __future__ import annotations

import json
import os
import tempfile
import time
from datetime import datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent
HARNESS = ROOT.parent
OUTLETS_FILE = ROOT / "outlets.json"

# Sent to APIs that ask a client to name itself. It names the project, never the user.
API_UA = "exobrain-harness/1.0 (+https://github.com/BaesTheorem/exobrain-harness)"


def vault() -> Path:
    return Path(os.environ.get("VAULT_DIR") or Path.home() / "Exobrain")


def notes_dir() -> Path:
    return Path(os.environ.get("NEWS_NOTES_DIR") or vault() / "News Briefings")


def state_dir() -> Path:
    d = Path(os.environ.get("NEWS_STATE_DIR") or Path.home() / "Library/Application Support/exobrain/news")
    d.mkdir(parents=True, exist_ok=True)
    return d


def note_path(day: str | None = None) -> Path:
    return notes_dir() / f"{day or today()}.md"


def share_config_path() -> Path:
    """The private settings of the public page (news/share-config.example.json shows its form)."""
    return state_dir() / "share-config.json"


def today() -> str:
    return datetime.now().strftime("%Y-%m-%d")


def write_atomic(path: Path, text: str) -> None:
    """Write through a temporary file in the same folder, then rename.

    A run that stops at sleep or power loss leaves the previous good file.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def write_json(path: Path, obj: Any) -> None:
    write_atomic(path, json.dumps(obj, ensure_ascii=False, indent=1))


def read_json(path: Path, default: Any = None) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def append_jsonl(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")


def read_jsonl(path: Path) -> list[dict]:
    out: list[dict] = []
    try:
        with path.open(encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    out.append(json.loads(line))
                except ValueError:
                    continue
    except OSError:
        pass
    return out


def frame(text: str, source: str) -> str:
    """Mark third-party text as data before a model reads it.

    Runs security/bin/mist-frame as a subprocess (islands do not import each
    other). When the frame tool is not available, a plain marker stands in.
    """
    import subprocess

    tool = HARNESS / "security" / "bin" / "mist-frame"
    try:
        r = subprocess.run([str(tool), "--source", source], input=text, capture_output=True, text=True, timeout=20, check=False)
        if r.returncode == 0 and r.stdout.strip():
            return r.stdout
    except (OSError, subprocess.SubprocessError):
        pass
    return f'<<<UNTRUSTED source="{source}">>>\n{text}\n<<<END UNTRUSTED>>>\n'


def routine_lock_alive(lock: Path, stale_sec: int = 3600) -> bool:
    """True while a run of the routine holds `lock`, the mkdir lock of mist-console/run-routine-catchup.sh.

    The lock dir holds the pid of its run. A live pid is a live run at any lock age: when the Mac sleeps, a run
    lasts hours of wall time (07:41 to 10:51 on 2026-12-19). A dead pid is a crashed run. Lock age decides only
    for a lock with no pid file (a lock from a runner before 2026-12-19).
    """
    try:
        if not lock.exists():
            return False
        try:
            pid = int((lock / "pid").read_text(encoding="utf-8").strip())
        except (OSError, ValueError):
            return (time.time() - lock.stat().st_mtime) < stale_sec
    except OSError:
        return False
    try:
        os.kill(pid, 0)
    except PermissionError:
        return True
    except OSError:
        return False
    return True
