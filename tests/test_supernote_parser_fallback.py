"""supernote-parser.py reads a wedged DriveFS file through drive-fetch."""

import errno
import sys
import types
from pathlib import Path

import pytest
from conftest import load_script

# The pytest interpreter can lack supernotelib; read_note_bytes does not use it.
sys.modules.setdefault("supernotelib", types.ModuleType("supernotelib"))
sp = load_script("transcript-processing/supernote-parser.py")


def test_edeadlk_falls_back_to_drive_fetch(monkeypatch):
    real_read = Path.read_bytes
    calls = []

    def read_bytes(self):
        if self.name == "wedged.note" and "drive" in str(self):
            raise OSError(errno.EDEADLK, "Resource deadlock avoided")
        return real_read(self)

    def fake_run(cmd, **kw):
        calls.append(cmd)
        Path(cmd[cmd.index("-o") + 1]).write_bytes(b"NOTEBYTES")

    monkeypatch.setattr(Path, "read_bytes", read_bytes)
    monkeypatch.setattr(sp.subprocess, "run", fake_run)
    assert sp.read_note_bytes("/drive/wedged.note") == b"NOTEBYTES"
    assert calls and calls[0][2] == "/drive/wedged.note"


def test_other_oserrors_still_raise(tmp_path):
    with pytest.raises(FileNotFoundError):
        sp.read_note_bytes(str(tmp_path / "missing.note"))
