#!/usr/bin/env python3
"""Find the AI bills filed in the Missouri General Assembly, House and Senate.

Reads the two chambers' own bill lists (house.mo.gov billlist.aspx and the
Senate BillTracking BillList page), keeps every bill whose official short title
matches AI_TITLE, downloads the introduced text (House LR-number PDF, Senate
pdf-bill/intro PDF), and records which oversight terms each text contains.

    python3 congress/mo_ai_bill_scan.py --year 2027 -o /tmp/mo-ai-bills.json
    python3 congress/mo_ai_bill_scan.py --year 2027 --since /tmp/mo-ai-bills.json

--since prints only the bills that are new compared to an earlier JSON run, so a
repeat run during prefiling and the session shows what was filed in between.

The title filter is deliberately broad (data centers and likeness included);
the `terms` field is a keyword aid for a human read, not a verdict. A Senate
bill can be listed before its text is posted: those carry text_status "none".
Needs pdftotext (poppler).
"""
import argparse
import html
import json
import re
import subprocess
import sys
import tempfile
import urllib.request
from pathlib import Path

UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0 Safari/537.36")
AI_TITLE = re.compile(
    r"artificial intel|\bAI\b|algorithm|chatbot|deepfake|synthetic media"
    r"|machine learning|automated decision|data cent|generative"
    r"|digital (replica|media)|computer-generated|frontier|likeness", re.I)
TERMS = {
    "frontier_compute": r"10\^?2[56]|ten raised to the twenty-(fifth|sixth)",
    "automated_ai_rd": r"automate artificial intelligence research",
    "internal_use": r"internal(ly)? (use|deploy)",
    "catastrophic_risk": r"catastrophic risk",
    "deploy_bar": r"shall not deploy",
    "suspend_development": r"suspend development",
    "whistleblower": r"covered employee",
    "procurement": r"\bprocure|state agenc(y|ies) shall not (purchase|contract)",
    "ag_enforcement": r"attorney general",
}


def get(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=60) as r:
        return r.read()


def pdf_text(url: str) -> str | None:
    try:
        data = get(url)
    except Exception:
        return None
    if not data.startswith(b"%PDF"):
        return None
    with tempfile.NamedTemporaryFile(suffix=".pdf") as f:
        f.write(data)
        f.flush()
        out = subprocess.run(["pdftotext", f.name, "-"], capture_output=True, text=True)
    return re.sub(r"\s+", " ", out.stdout)


def house(year: int) -> list[dict]:
    s = get("https://house.mo.gov/billlist.aspx").decode("utf-8", "ignore")
    rows = re.findall(
        r'bill=([A-Z]+\d+)&year=%d[^>]*>[^<]*</a></td><td><a[^>]*>([^<]*)</a>'
        r'.*?reportlongtitle"><td>&nbsp;</td><td colspan="4">(.*?)</td>' % year, s, re.S)
    out = []
    for bill, sponsor, desc in rows:
        desc = html.unescape(desc).strip()
        lr, _, title = desc.partition(" - ")
        out.append({"chamber": "House", "bill": re.sub(r"(\D+)(\d+)", r"\1 \2", bill),
                    "sponsor": sponsor.strip(), "title": title.strip() or desc,
                    "url": f"https://house.mo.gov/Bill.aspx?bill={bill}&year={year}&code=R",
                    "text_url": f"https://documents.house.mo.gov/billtracking/bills{str(year)[2:]}1/hlrbillspdf/{lr.strip()}.pdf"})
    return out


def senate(year: int) -> list[dict]:
    s = get(f"https://www.senate.mo.gov/BillTracking/Bills/BillList?year={year}&session=R").decode("utf-8", "ignore")
    t = re.sub(r"<script.*?</script>|<style.*?</style>", "", s, flags=re.S)
    t = html.unescape(re.sub(r"<[^>]+>", "\n", t))
    rows = re.findall(r"\n((?:SB|SJR) \d+)\nSponsor:\n([^\n]+)\n\s*([^\n]+)", re.sub(r"\n\s*\n+", "\n", t))
    yy = str(year)[2:]
    return [{"chamber": "Senate", "bill": b, "sponsor": sp.strip(), "title": d.strip(),
             "url": f"https://www.senate.mo.gov/BillTracking/Bills/BillList?year={year}&session=R",
             "text_url": f"https://www.senate.mo.gov/{yy}info/pdf-bill/intro/{b.replace(' ', '')}.pdf"}
            for b, sp, d in rows]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--year", type=int, required=True)
    ap.add_argument("-o", "--out", type=Path)
    ap.add_argument("--since", type=Path, help="earlier JSON run; print only new bills")
    a = ap.parse_args()
    bills = [b for b in house(a.year) + senate(a.year) if AI_TITLE.search(b["title"])]
    old = set()
    if a.since and a.since.exists():
        old = {b["bill"] for b in json.loads(a.since.read_text())["bills"]}
    for b in bills:
        text = pdf_text(b["text_url"])
        b["text_status"] = "ok" if text else "none"
        b["terms"] = sorted(k for k, p in TERMS.items() if text and re.search(p, text, re.I))
        b["new"] = bool(old) and b["bill"] not in old
    shown = [b for b in bills if b["new"]] if old else bills
    for b in shown:
        print(f'{b["bill"]:8} {b["sponsor"][:22]:22} {b["title"][:90]}  [{",".join(b["terms"])}]')
    print(f"{len(bills)} AI-related bills ({len(shown)} shown)", file=sys.stderr)
    if a.out:
        tmp = a.out.with_suffix(".tmp")
        tmp.write_text(json.dumps({"year": a.year, "bills": bills}, indent=1))
        tmp.replace(a.out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
