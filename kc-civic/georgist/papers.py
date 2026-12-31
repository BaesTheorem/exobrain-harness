"""Text of the papers behind a record: PDFs, Word files and scans.

INVARIANTS:
- A download goes into its own new folder and is only data. pdftotext, textutil
  and tesseract read it, and nothing runs it.
- `find_quote` is the check behind each number in a note. It compares letters and
  digits only, so a line break or a curly quote cannot fail a true quote, and a
  changed digit cannot pass.
- "Not available" is an answer about this minute. The file server of the city refuses a
  request now and then with a 404, so `read` tries again, and the caller must not take
  the paper as missing.
- Letters, speaker cards and petitions from the public are counted, and no model gets
  them. They hold other people's names and addresses, and a position does not need them.
  The name of the paper shows most of them, and `mailed` finds the others by their text.
  The one exception is the owner's own letter (testimony.own), so a draft does not repeat it.
"""

from __future__ import annotations

import hashlib
import html
import io
import re
import shutil
import subprocess
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from email.utils import parsedate_to_datetime
from pathlib import Path

from kccivic.legistar import UA

from .store import data_dir

MAX_BYTES = 60 * 1024 * 1024
OCR_PAGES = 14
WAITS = (0, 3, 10)   # seconds before each try
WORDS = 12           # a page with a smaller number of words is a scan, or empty
# The names that the clerk gives to papers from the public, checked on the 815 papers of 139 tracked files (2026-12-30).
# A petition to create a district is a city paper, and a signature page is not.
TESTIMONY = re.compile(r"testimo|public comment|comment card|speaker card|communications received|\bcomments on\b|petitions? pages|(?:protest|notarized) (?:petition|letter)|council letter|"
                       r"letters?[ _-]*(?:(?:of|in)[ _-]*(?:support|opp|concern)|to (?:the )?(?:mayor|(?:city )?council))|opposition[ _]+(?:letter|to|for|of)(?![a-z])|"
                       r"support\w*[ _]+(?:letter|(?:(?:for|of|to)[ _]+)?(?:ord|res)|(?:for|of) .*\d{6}|\d{6})|^(?:gmail|outlook|fwd?)\b", re.I)
MAILED = re.compile(r"public\.testimony@kcmo\.org|this email originated from outside", re.I)


def tool(name: str) -> str:
    return shutil.which(name) or f"/opt/homebrew/bin/{name}"


def _run(cmd: list[str], timeout: int = 120) -> str:
    try:
        p = subprocess.run(cmd, capture_output=True, timeout=timeout, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return p.stdout.decode("utf-8", "replace")


def download(url: str, timeout: int = 90) -> bytes:
    safe = urllib.parse.quote(url, safe=":/?&=%#+,;@()'!*~$")
    req = urllib.request.Request(safe, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read(MAX_BYTES + 1)


def stamp(url: str) -> tuple[str, str]:
    """(a mark that changes with the file, the day of the change). Empty when the server does not answer."""
    req = urllib.request.Request(urllib.parse.quote(url, safe=":/?&=%#+,;@()'!*~$"), headers={"User-Agent": UA}, method="HEAD")
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            when, tag = r.headers.get("Last-Modified") or "", r.headers.get("ETag") or ""
    except (urllib.error.URLError, TimeoutError, ConnectionError):
        return "", ""
    return tag or when, parsedate_to_datetime(when).date().isoformat() if when else ""


def ocr(pdf: Path, first: int = 1, last: int = OCR_PAGES) -> str:
    out = []
    with tempfile.TemporaryDirectory(prefix="georgist-") as tmp:
        _run([tool("pdftoppm"), "-r", "150", "-gray", "-png", "-f", str(first), "-l", str(last), str(pdf), f"{tmp}/p"], 180)
        for img in sorted(Path(tmp).glob("p-*.png")):
            out.append(_run([tool("tesseract"), str(img), "-", "--psm", "6"], 60))
    return "\f".join(out)


def with_scans(pdf: Path, text: str) -> str:
    """The text of a PDF where some pages are scans. Those pages go through OCR, the last ones first."""
    pages = text.split("\f")
    blank = [n for n, t in enumerate(pages, 1) if len(re.findall(r"[A-Za-z]{3,}", t)) < WORDS]
    for n in blank[-OCR_PAGES - 1:]:
        got = ocr(pdf, n, n)
        if len(re.findall(r"[A-Za-z]{3,}", got)) >= WORDS:
            pages[n - 1] = got
    return "\f".join(pages)


def to_text(data: bytes) -> tuple[str, str]:
    """(text, how it was read). An unknown format gives no text, and says so."""
    with tempfile.TemporaryDirectory(prefix="georgist-") as tmp:
        if data[:5] == b"%PDF-":
            p = Path(tmp) / "a.pdf"
            p.write_bytes(data)
            text = _run([tool("pdftotext"), "-layout", str(p), "-"])
            if len(re.sub(r"\W", "", text)) >= 150:
                return with_scans(p, text), "pdf"
            return ocr(p), "scan"
        if data[:4] == b"PK\x03\x04":
            try:
                parts = zipfile.ZipFile(io.BytesIO(data))
            except zipfile.BadZipFile:
                return "", "not readable"
            if any(n.startswith("word/") for n in parts.namelist()):
                p = Path(tmp) / "a.docx"
                p.write_bytes(data)
                return _run(["/usr/bin/textutil", "-convert", "txt", "-stdout", str(p)]), "word"
            return slides(parts) or sheets(parts), "office"
    return "", "not readable"


def _part(z: zipfile.ZipFile, name: str) -> str:
    """One XML part of an Office file as text. A pattern reads it and no XML parser does, and a part that is too large is left out."""
    return z.read(name).decode("utf-8", "replace") if name in z.namelist() and z.getinfo(name).file_size < 30_000_000 else ""


def _numbered(z: zipfile.ZipFile, pattern: str) -> list[str]:
    found = [(int(m[1]), n) for n in z.namelist() if (m := re.fullmatch(pattern, n))]
    return [n for _, n in sorted(found)]


def slides(z: zipfile.ZipFile) -> str:
    out = []
    for name in _numbered(z, r"ppt/slides/slide(\d+)\.xml"):
        lines = ["".join(re.findall(r"<a:t>([^<]*)</a:t>", p)) for p in re.findall(r"(?s)<a:p>.*?</a:p>|<a:p .*?</a:p>", _part(z, name))]
        out.append(html.unescape("\n".join(x for x in lines if x.strip())))
    return "\f".join(out)


def sheets(z: zipfile.ZipFile) -> str:
    shared = ["".join(re.findall(r"<t(?: [^>]*)?>([^<]*)</t>", s)) for s in re.findall(r"(?s)<si>(.*?)</si>", _part(z, "xl/sharedStrings.xml"))]
    out = []
    for name in _numbered(z, r"xl/worksheets/sheet(\d+)\.xml"):
        for row in re.findall(r"(?s)<row\b.*?</row>", _part(z, name)):
            cells = []
            for kind, body in re.findall(r"(?s)<c\b([^>]*[^/])>(.*?)</c>", row):
                got = re.search(r"<v>([^<]*)</v>|<t(?: [^>]*)?>([^<]*)</t>", body)
                value = (got[1] or got[2] or "") if got else ""
                cells.append(shared[int(value)] if 't="s"' in kind and value.isdigit() and int(value) < len(shared) else value)
            if any(c.strip() for c in cells):
                out.append(html.unescape(" | ".join(c for c in cells if c.strip())))
        out.append("\f")
    return "\n".join(out)


def _cache(name: str) -> Path:
    return data_dir() / "files" / (hashlib.sha256(name.encode()).hexdigest()[:24] + ".txt")


def keep(url: str, text: str) -> None:
    """Put the text of a paper in the cache. A later reading gets it there, also when only a browser can open the page."""
    path = _cache(url)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def mailed(text: str) -> bool:
    """The start of the text shows a letter to the city. The clerk files some of them under the name of the sender only."""
    return bool(MAILED.search(text[:1500]))


def read(url: str, name: str = "") -> tuple[str, str]:
    """The text behind a URL, from the cache when it was read before. `name` is the cache key for a link that is signed and changes."""
    if not url:
        return "", "no link"
    cache = _cache(name or url)
    if cache.exists():
        return cache.read_text(encoding="utf-8"), "cache"
    data, why = b"", ""
    for wait in WAITS:
        time.sleep(wait)
        try:
            data, why = download(url), ""
            break
        except (urllib.error.URLError, TimeoutError, ConnectionError, ValueError) as e:
            why = f"not available ({getattr(e, 'code', '') or type(e).__name__})"
    if why:
        return "", why
    if len(data) > MAX_BYTES:
        return "", "too large"
    text, how = to_text(data)
    if text.strip():
        keep(name or url, text)
    return text, how


# ---------------------------------------------------------------- what a model gets to see

SIGNAL = re.compile(
    r"\$\s?\d|\bacres?\b|square f|assessed|market value|appraisal|abate|exempt|in lieu of tax|PILOT|increment|"
    r"land (?:value|use|bank|sale)|vacant|blight|parking|density|dwelling|units?\b|but.for|surplus|taxing|"
    r"school district|years?\b|sales tax|special assessment|purchase price|convey|vacat|easement|registration", re.I)


def tidy(text: str) -> str:
    text = re.sub(r"[ \t]+", " ", text.replace("\r", ""))
    return re.sub(r"\n\s*\n+", "\n\n", text).strip()


def words_of(name: str) -> frozenset[str]:
    """The words that identify a project in a long paper."""
    common = {"project", "plan", "area", "street", "avenue", "development", "redevelopment", "city", "city's", "board", "costs", "with", "from", "this", "that", "approval",
              "consideration", "kansas", "missouri", "funds", "tax", "increment", "financing", "commission", "amendment"}
    return frozenset(re.findall(r"[a-z0-9]{4,}", name.lower())) - common


def excerpt(text: str, limit: int, focus: frozenset[str] = frozenset()) -> str:
    """The start of a long paper, then its passages in order: those that name the item in `focus`, then those with the most money, land and tax words."""
    text = tidy(text)
    if len(text) <= limit:
        return text
    head = text[: limit // 3]
    rest = text[len(head):]
    parts = [p for p in re.split(r"\n\n|\f", rest) if len(p) > 40]
    chunks: list[str] = []
    for p in parts:
        chunks += [p[i:i + 1200] for i in range(0, len(p), 1200)]

    def score(chunk: str) -> float:
        share = len(focus & set(re.findall(r"[a-z0-9]{4,}", chunk.lower()))) / len(focus) if focus else 0.0
        return len(SIGNAL.findall(chunk)) / (len(chunk) + 200) + (share if share >= 0.4 else 0.0)

    scored = sorted(range(len(chunks)), key=lambda i: -score(chunks[i]))
    room, keep = limit - len(head), set()
    for i in scored:
        if len(chunks[i]) + 8 > room:
            continue
        keep.add(i)
        room -= len(chunks[i]) + 8
        if room < 200:
            break
    return head + "\n[...]\n" + "\n[...]\n".join(chunks[i] for i in sorted(keep))


def _letters(text: str) -> str:
    return re.sub(r"[^a-z0-9$%]+", "", text.lower())


def find_quote(quote: str, sources: dict[str, str]) -> str | None:
    """The name of the source that holds the quote, or None. An ellipsis splits a quote into parts."""
    parts = [_letters(p) for p in re.split(r"\.\.\.|…|\[[^\]]*\]", quote)]
    parts = [p for p in parts if p]
    if not parts or sum(map(len, parts)) < 8:
        return None
    for name, text in sources.items():
        body = _letters(text)
        at = 0
        for p in parts:
            at = body.find(p, at)
            if at < 0:
                break
            at += len(p)
        else:
            return name
    return None
