"""procname: a retired app must not stop the rebuild of the other shims."""

import importlib.machinery
import importlib.util
import json
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
_loader = importlib.machinery.SourceFileLoader("script_procname", str(REPO / "bin" / "procname"))
_spec = importlib.util.spec_from_loader(_loader.name, _loader)
assert _spec
mod = importlib.util.module_from_spec(_spec)
_loader.exec_module(mod)
real_state = mod.state


@pytest.fixture
def pn(tmp_path, monkeypatch):
    monkeypatch.setattr(mod, "OUT", tmp_path)
    monkeypatch.setattr(mod, "MANIFEST", tmp_path / "manifest.json")
    monkeypatch.setattr(mod, "state", lambda exe: ["same"])
    return mod


def names(pn):
    return sorted(json.loads(pn.MANIFEST.read_text()))


def test_verify_drops_an_entry_with_no_shim_and_no_target(pn, tmp_path):
    pn.save({"retired": {"target": str(tmp_path / "nope")}, "live": {"target": sys.executable}})
    assert pn.verify() == 0
    assert names(pn) == ["live"]


def test_verify_fails_when_only_the_target_is_gone(pn, tmp_path):
    (tmp_path / "broken").touch()
    pn.save({"broken": {"target": str(tmp_path / "nope")}})
    assert pn.verify() == 1
    assert names(pn) == ["broken"]


def test_rebuild_continues_after_a_failure(pn, tmp_path, monkeypatch):
    (tmp_path / "a-broken").touch()
    pn.save({"a-broken": {"target": str(tmp_path / "nope")}, "z-live": {"target": sys.executable}})
    real, built = pn.build, []

    def build(name, target):
        if name == "a-broken":
            return real(name, target)  # exits: the target is not executable
        built.append(name)
        return tmp_path / name

    monkeypatch.setattr(pn, "build", build)
    assert pn.rebuild() == 1
    assert built == ["z-live"]


def test_verify_reports_a_missing_shim_with_a_live_target(pn, monkeypatch, capsys):
    monkeypatch.setattr(pn, "state", real_state)
    pn.save({"live": {"target": sys.executable}})
    assert pn.verify() == 1
    assert "FAIL live" in capsys.readouterr().out
