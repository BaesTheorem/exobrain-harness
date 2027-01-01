"""gdoc-edit writes only the words that differ, or nothing at all."""

import importlib.machinery
import importlib.util
import pathlib

import pytest

_PATH = pathlib.Path(__file__).resolve().parent.parent / "bin" / "gdoc-edit"
_loader = importlib.machinery.SourceFileLoader("gdoc_edit", str(_PATH))
_spec = importlib.util.spec_from_loader("gdoc_edit", _loader)
assert _spec is not None
gdoc = importlib.util.module_from_spec(_spec)
_loader.exec_module(gdoc)


def _units(text):
    return len(text.encode("utf-16-le")) // 2


def _doc(*paras, cell=None):
    """A document body: each paragraph in two runs, then an optional table cell."""
    at, content = 1, []

    def para(text):
        nonlocal at
        start, mid, elements = at, len(text) // 2, []
        for run in (text[:mid], text[mid:]):
            elements.append({"startIndex": at, "endIndex": at + _units(run), "textRun": {"content": run}})
            at += _units(run)
        return {"startIndex": start, "endIndex": at, "paragraph": {"elements": elements}}

    for p in paras:
        content.append(para(p))
    if cell is not None:
        at += 3  # the table, row and cell each take one index
        content.append({"table": {"tableRows": [{"tableCells": [{"content": [para(cell)]}]}]}})
    return content


def _apply(content, requests):
    """Run the requests in order on the UTF-16 text, as the Docs API does."""
    units = [""] * 4000
    for text, where in gdoc.paragraphs(content):
        for ch, at in zip(text, where[:-1], strict=True):
            units[at] = ch
    for r in requests:
        if "insertText" in r:
            at, text = r["insertText"]["location"]["index"], r["insertText"]["text"]
            units[at:at] = list(text)
        else:
            span = r["deleteContentRange"]["range"]
            del units[span["startIndex"] : span["endIndex"]]
    return "".join(units)


def test_insert_replace_and_table_cell():
    content = _doc("A fee for each Building;\n", "😀 The code uses the test: six months.\n", cell="each Building;\n")
    edits = [
        {"find": "each Building;", "replace": "each Building with a violation;", "count": 2},
        {"find": "The code uses the test:", "replace": "The question and the code use the test for homes:"},
    ]
    requests, after = gdoc.plan(list(gdoc.paragraphs(content)), edits)
    assert _apply(content, requests) == "".join(after)
    assert after == [
        "A fee for each Building with a violation;\n",
        "😀 The question and the code use the test for homes: six months.\n",
        "each Building with a violation;\n",
    ]


def test_shared_words_are_not_rewritten():
    content = _doc("each parcel with a Building;\n")
    edit = {"find": "parcel with a Building;", "replace": "parcel with a Building that is vacant;"}
    requests, _ = gdoc.plan(list(gdoc.paragraphs(content)), [edit])
    assert [list(r) for r in requests] == [["insertText"]]
    assert requests[0]["insertText"]["text"] == " that is vacant"


@pytest.mark.parametrize(
    "edits",
    [
        [{"find": "lot", "replace": "parcel"}],  # in the text two times
        [{"find": "house", "replace": "home"}],  # not in the text
        [{"find": "a lot or", "replace": "x"}, {"find": "lot or a", "replace": "y"}],  # overlap
    ],
)
def test_an_unclear_edit_stops_before_any_request(edits):
    with pytest.raises(SystemExit):
        gdoc.plan(list(gdoc.paragraphs(_doc("a lot or a lot\n"))), edits)
