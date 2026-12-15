"""podcast/bin/pod: word order in `fix`, clean-verbatim text rules, caption cue timing."""

from __future__ import annotations

import argparse
import importlib.machinery
import importlib.util
import json
import sys
import types
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("numpy")
REPO = Path(__file__).resolve().parents[1]


def _load_pod() -> Any:
    # The steps tested here do not touch audio, so a stub stands in when soundfile is missing.
    stub = None
    try:
        import soundfile  # noqa: F401
    except ImportError:
        stub = sys.modules.setdefault("soundfile", types.ModuleType("soundfile"))
    loader = importlib.machinery.SourceFileLoader("script_pod", str(REPO / "podcast/bin/pod"))
    spec = importlib.util.spec_from_loader("script_pod", loader)
    assert spec
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    if stub is not None and sys.modules.get("soundfile") is stub:
        del sys.modules["soundfile"]
    return mod


pod = _load_pod()


def W(text: str, t0: float, spk: str = "A", seg: int = 0, step: float = 0.3) -> list[dict]:
    return [{"w": x, "start": round(t0 + i * step, 3), "end": round(t0 + i * step + 0.25, 3), "spk": spk, "seg": seg}
            for i, x in enumerate(text.split())]


def words(ws: list[dict]) -> str:
    return " ".join(w["w"] for w in ws)


def test_fix_keeps_the_reading_order_of_crosstalk(tmp_path):
    # A's sentence and B's reply overlap in time; the file order is the reading order.
    ws = W("for her child.", 10.0, "A") + W("Yeah, that would be hilarious.", 10.2, "B", seg=1) + W("look...", 20.0, "B", seg=2)
    (tmp_path / "w.json").write_text(json.dumps({"words": ws}))
    (tmp_path / "f.json").write_text(json.dumps([{"start": 19.9, "end": 20.4, "turns": [["B", "look like a fool.", 20.0, 21.0]]}]))
    pod.cmd_fix(argparse.Namespace(words=str(tmp_path / "w.json"), fixes=str(tmp_path / "f.json"), out=str(tmp_path / "o.json")))
    out = json.loads((tmp_path / "o.json").read_text())["words"]
    assert words(out) == "for her child. Yeah, that would be hilarious. look like a fool."
    assert {w["seg"] for w in out[-4:]} == {3}


def test_fix_puts_new_words_where_the_old_ones_were(tmp_path):
    ws = W("she thinks you're", 5.0) + W("And then", 7.0)
    (tmp_path / "w.json").write_text(json.dumps({"words": ws}))
    (tmp_path / "f.json").write_text(json.dumps([{"start": 5.0, "end": 5.8, "turns": [["A", "she thinks you're fake.", 5.0, 6.2]]}]))
    pod.cmd_fix(argparse.Namespace(words=str(tmp_path / "w.json"), fixes=str(tmp_path / "f.json"), out=str(tmp_path / "o.json")))
    assert words(json.loads((tmp_path / "o.json").read_text())["words"]) == "she thinks you're fake. And then"


def test_stutter_merge_keeps_the_first_case():
    assert words(pod.clean_words(W("I'm sure Sure. a scientific study", 0))) == "I'm sure. A scientific study"


def test_filler_with_dots_takes_the_comma_with_it():
    assert words(pod.clean_words(W("She, uh... is married", 0))) == "She is married"
    assert words(pod.clean_words(W("I don't know, um.", 0))) == "I don't know."


def test_capital_from_a_chunk_start_becomes_lowercase():
    ws = W("in order to have Authentic connection, which", 0) + W("we want authentic people.", 5)
    assert words(pod.clean_words(ws)).startswith("In order to have authentic connection,")


def test_capitals_that_mean_something_stay():
    ws = W("I'm reading the Status Game now. In the status game it says", 0) + W("welcome to Coffee Chat with Alex.", 9)
    out = words(pod.clean_words(ws))
    assert "the Status Game now." in out and "to Coffee Chat with Alex." in out


def test_word_after_dots_keeps_its_case():
    assert words(pod.clean_words(W("or they... just keep it", 0))) == "Or they... just keep it"
    assert words(pod.clean_words(W("So... There seems, there needs", 0))) == "So... There seems, there needs"


@pytest.mark.skipif(not Path("/usr/share/dict/words").exists(), reason="needs the system word list")
def test_segment_start_capital_uses_the_word_list():
    ws = W("difficult to see that relationship", 0, seg=0) + W("Thriving. It might help", 2, seg=1)
    assert words(pod.clean_words(ws)) == "Difficult to see that relationship thriving. It might help"


def test_caption_cues_fit_two_lines_and_never_overlap(tmp_path):
    long = "And we all interpret the world differently, see the world differently, but some more than others such that"
    ws = W(long, 0.0, "A", step=0.2) + W("Yes.", 3.62, "B", seg=1)
    (tmp_path / "w.json").write_text(json.dumps({"words": ws}))
    out = tmp_path / "c.srt"
    pod.cmd_captions(argparse.Namespace(words=str(tmp_path / "w.json"), out=str(out), width=42, max_dur=6.0, names=True, cps=17.0))
    cues = [b.split("\n") for b in out.read_text().strip().split("\n\n")]
    assert all(len(line) <= 42 for c in cues for line in c[2:])

    def secs(ts: str) -> float:
        h, m, rest = ts.split(":")
        s, ms = rest.split(",")
        return int(h) * 3600 + int(m) * 60 + int(s) + int(ms) / 1000

    spans = [tuple(secs(x) for x in c[1].split(" --> ")) for c in cues]
    assert all(a[1] <= b[0] for a, b in zip(spans, spans[1:], strict=False))


def test_quick_turns_do_not_overlap(tmp_path):
    # A cue gets at least 0.5 s on screen, but never past the start of the next cue.
    (tmp_path / "w.json").write_text(json.dumps({"words": W("Nice.", 0.0, "A") + W("Yes.", 0.3, "B", seg=1)}))
    out = tmp_path / "c.srt"
    pod.cmd_captions(argparse.Namespace(words=str(tmp_path / "w.json"), out=str(out), width=42, max_dur=6.0, names=True, cps=17.0))
    first, second = (b.split("\n")[1].split(" --> ") for b in out.read_text().strip().split("\n\n"))
    assert first[1] <= second[0]
