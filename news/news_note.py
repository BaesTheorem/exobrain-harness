"""Read the structure of a news briefing note: frontmatter, sections, tables, links.

Pure text functions with no network and no file writes. The gate and the use
counter both read notes through this module, so one parser decides what a
"framing table" or a "Market Watch row" is.

A note is handled as a list of lines. Every item carries its line index, so the
gate can change one line and leave the rest of the file as the editor wrote it.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

# A link target can hold one level of balanced parentheses (a Wikipedia title, an old news CMS path).
LINK = re.compile(r"\[((?:[^\[\]]|\[[^\[\]]*\])*)\]\((https?://(?:[^\s()]|\([^\s()]*\))+)\)")
BARE_URL = re.compile(r"(?<![\[<\"'])\bhttps?://(?:[^\s()<>\]]|\([^\s()]*\))+")
H2 = re.compile(r"^##\s+(.+?)\s*$")
H3 = re.compile(r"^###\s+(.+?)\s*$")
PCT = re.compile(r"(?<![\w.])(\d{1,3}(?:\.\d+)?)\s?%")

# Section names as the skill writes them. Keys are the short names the tools use.
SECTIONS = {
    "top": "Top Stories", "orbit": "In Your Orbit", "washington": "Washington", "kc": "Kansas City",
    "blind": "Blind Spots", "markets": "Market Watch", "epistemic": "Epistemic Health Check",
}


@dataclass
class Section:
    key: str            # short key from SECTIONS, or "" for a section the skill does not define
    name: str
    start: int          # index of the "## " line
    end: int            # index one past the last line of the section


@dataclass
class Row:
    line: int
    cells: list[str]


@dataclass
class Table:
    start: int                      # index of the header line
    header: list[str]
    rows: list[Row] = field(default_factory=list)
    end: int = 0                    # index one past the last row


def split_frontmatter(lines: list[str]) -> tuple[int, int]:
    """(first, last) line indexes of the frontmatter block, exclusive of the --- lines. (0, 0) when none."""
    if not lines or lines[0].strip() != "---":
        return 0, 0
    for i in range(1, len(lines)):
        if lines[i].strip() == "---":
            return 1, i
    return 0, 0


def fm_list(lines: list[str], key: str) -> list[tuple[int, str]]:
    """The items of a YAML list in the frontmatter, as (line index, text without quotes)."""
    a, b = split_frontmatter(lines)
    out: list[tuple[int, str]] = []
    inside = False
    for i in range(a, b):
        ln = lines[i]
        if re.match(rf"^{re.escape(key)}\s*:", ln):
            inside = True
            continue
        if inside:
            m = re.match(r"^\s+-\s+(.*)$", ln)
            if m:
                out.append((i, unquote(m.group(1))))
            elif ln.strip() and not ln.startswith((" ", "\t")):
                break
    return out


def fm_value(lines: list[str], key: str) -> str | None:
    a, b = split_frontmatter(lines)
    for i in range(a, b):
        m = re.match(rf"^{re.escape(key)}\s*:\s*(.*)$", lines[i])
        if m:
            return unquote(m.group(1))
    return None


def set_fm_value(lines: list[str], key: str, value: str) -> list[str]:
    """Return the lines with one scalar frontmatter key set. Adds a frontmatter block when there is none."""
    a, b = split_frontmatter(lines)
    new = f"{key}: {value}"
    if not b:
        return ["---", new, "---", *lines]
    out = list(lines)
    for i in range(a, b):
        if re.match(rf"^{re.escape(key)}\s*:", out[i]):
            out[i] = new
            return out
    out.insert(b, new)
    return out


def unquote(s: str) -> str:
    s = s.strip()
    if len(s) >= 2 and s[0] == s[-1] and s[0] in "\"'":
        body = s[1:-1]
        return body.replace('\\"', '"') if s[0] == '"' else body.replace("''", "'")
    return s


def yaml_quote(s: str) -> str:
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


def sections(lines: list[str]) -> list[Section]:
    marks: list[tuple[int, str]] = []
    fence = False
    for i, ln in enumerate(lines):
        if ln.lstrip().startswith("```"):
            fence = not fence
        if fence:
            continue
        m = H2.match(ln)
        if m:
            marks.append((i, m.group(1)))
    out = []
    for n, (i, name) in enumerate(marks):
        end = marks[n + 1][0] if n + 1 < len(marks) else len(lines)
        key = next((k for k, v in SECTIONS.items() if name.lower().startswith(v.lower())), "")
        out.append(Section(key, name, i, end))
    return out


def section(lines: list[str], key: str) -> Section | None:
    return next((s for s in sections(lines) if s.key == key), None)


def section_of(secs: list[Section], line: int) -> str:
    for s in secs:
        if s.start <= line < s.end:
            return s.key or s.name
    return "head"


def stories(lines: list[str], sec: Section) -> list[tuple[int, int, str]]:
    """The ### blocks inside a section, as (start, end, title)."""
    marks = [(i, m.group(1)) for i in range(sec.start + 1, sec.end) if (m := H3.match(lines[i]))]
    return [(i, marks[n + 1][0] if n + 1 < len(marks) else sec.end, t) for n, (i, t) in enumerate(marks)]


def split_row(line: str) -> list[str]:
    """Cells of one table line. A pipe inside a link or after a backslash does not split."""
    s = line.strip()
    if s.startswith("|"):
        s = s[1:]
    if s.endswith("|") and not s.endswith("\\|"):
        s = s[:-1]
    cells: list[str] = []
    cur = []
    depth = 0
    i = 0
    while i < len(s):
        ch = s[i]
        if ch == "\\" and i + 1 < len(s):
            cur.append(s[i:i + 2])
            i += 2
            continue
        if ch in "[(":
            depth += 1
        elif ch in "])" and depth:
            depth -= 1
        if ch == "|" and depth == 0:
            cells.append("".join(cur).strip())
            cur = []
        else:
            cur.append(ch)
        i += 1
    cells.append("".join(cur).strip())
    return cells


def is_rule(line: str) -> bool:
    return bool(re.match(r"^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$", line))


def tables(lines: list[str], start: int = 0, end: int | None = None) -> list[Table]:
    end = len(lines) if end is None else end
    out: list[Table] = []
    i = start
    while i < end - 1:
        if lines[i].lstrip().startswith("|") and is_rule(lines[i + 1]):
            t = Table(i, split_row(lines[i]))
            j = i + 2
            while j < end and lines[j].lstrip().startswith("|"):
                t.rows.append(Row(j, split_row(lines[j])))
                j += 1
            t.end = j
            out.append(t)
            i = j
        else:
            i += 1
    return out


def is_framing(t: Table) -> bool:
    h = [c.lower() for c in t.header]
    return len(h) >= 3 and h[0].startswith("outlet") and "headline" in h[1] and "lean" in h[-1]


def is_market(t: Table) -> bool:
    h = [c.lower() for c in t.header]
    return bool(h) and h[0].startswith("market")


def links(text: str) -> list[tuple[str, str]]:
    """Markdown links as (text, url). Trailing punctuation is not part of a URL."""
    return [(m.group(1), m.group(2)) for m in LINK.finditer(text)]


def all_urls(text: str) -> list[str]:
    urls = [u for _, u in links(text)]
    stripped = LINK.sub(" ", text)
    urls += [m.group(0).rstrip(".,;:!?") for m in BARE_URL.finditer(stripped)]
    return urls


def link_text(cell: str) -> str:
    """The visible text of a cell: link targets removed, emphasis marks removed."""
    s = LINK.sub(lambda m: m.group(1), cell)
    return re.sub(r"[*_`]", "", s).strip()


def strip_quotes(s: str) -> str:
    """Remove the one pair of quote marks that wraps the text. The marks of a quotation inside the text stay.

    `"'Catastrophe': Huang criticized"` gives `'Catastrophe': Huang criticized`. Before 2026-12-11 every
    quote mark at the two ends went, and the gate wrote two headlines back with one mark of a pair gone.
    """
    s = s.strip()
    if len(s) < 2:
        return s
    for a, b in (('"', '"'), ("“", "”")):
        if s[0] == a and s[-1] == b:
            return s[1:-1].strip()
    for a, b in (("'", "'"), ("‘", "’")):
        if s[0] == a and s[-1] == b and a not in s[1:-1] and b not in s[1:-1]:
            return s[1:-1].strip()
    return s


def percents(text: str) -> list[float]:
    """Percent figures in visible text (link targets are removed first)."""
    return [float(m.group(1)) for m in PCT.finditer(LINK.sub(lambda m: m.group(1), text))]


def words(text: str) -> int:
    """Words a person reads: link targets, table rules and markup are not words."""
    s = LINK.sub(lambda m: m.group(1), text)
    s = re.sub(r"https?://\S+", " ", s)
    s = re.sub(r"<!--.*?-->", " ", s, flags=re.S)
    s = re.sub(r"^\s*\|?[\s:|-]+\|?\s*$", " ", s, flags=re.M)
    s = re.sub(r"[#>*_`|\[\]]", " ", s)
    return len(re.findall(r"[A-Za-z0-9][A-Za-z0-9'’.,%$-]*", s))


def section_words(lines: list[str]) -> dict[str, int]:
    return {(s.key or s.name): words("\n".join(lines[s.start + 1:s.end])) for s in sections(lines)}


def body_words(lines: list[str]) -> int:
    _, b = split_frontmatter(lines)
    return words("\n".join(lines[b + 1 if b else 0:]))
