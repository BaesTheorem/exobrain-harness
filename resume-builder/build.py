#!/usr/bin/env python3
"""
Reusable resume + cover-letter PDF builder for Alex's job search.

Why this exists: tailoring a resume to a JD used to mean hand-rebuilding the
HTML/CSS every time. Now the canonical content lives in data/resume_data.json,
per-JD tweaks live in a small tailoring JSON, and this script renders a
pixel-stable PDF whose metadata is scrubbed to look human-authored (not the
Skia/PDF + HeadlessChrome fingerprint a raw Chrome/Playwright print leaves).

Findings baked in (see ATS & AI-Screening Playbook in the vault):
  - Real, selectable, single-column text (the #1 ATS auto-fail is unparseable PDFs).
  - Standard section headings, standard fonts, no tables/columns/graphics.
  - Clean DocInfo metadata: Author = Alex Hedtke, Title = "Resume - Alex Hedtke",
    a normal word-processor Producer/Creator, plausible timestamps.
  - Human filename: Alex_Hedtke_Resume[_<Tag>].pdf.
The prose itself (burstiness, no AI vocabulary, no em dashes) is the job of
/de-ai on the tailored summary/bullets and the cover letter, not this script.

USAGE
  # Canonical resume:
  python3 build.py resume
  # Editable Word version of the same (canonical or tailored):
  python3 build.py resume --docx
  # Tailored resume for a JD:
  python3 build.py resume --tailor tailoring/acme.json
  # Cover letter (markdown body = everything from the date line down):
  python3 build.py cover --md tailoring/acme_cover.md --company "Acme Corp" --tag ACME

Output defaults to ~/Downloads/. Requires: playwright (chromium), pypdf, qpdf; python-docx for --docx.

TAILORING SCHEMA (all keys optional):
  {
    "tag": "ACME",                          # filename suffix + PDF title
    "summary": "...override summary...",     # must keep the tenure-first opener
    "skills_append": {"Security": "extra, truthful, ATS keywords"},
    "experience_bullets": {                  # replace a job's bullets (reorder/polish)
        "job1": ["bullet 1", "bullet 2", ...]
    },
    "title_suffix": {                        # opt-in note appended to a job's title line
        "job1": " (contract ended)"
    },
    "leadership_include": ["ea_kc"],         # switch on an optional canonical entry
    "leadership": [                          # replace the Leadership and Community entries
        {"title": "Role | Org | Dates", "bullets": ["..."]}
    ],
    "projects_exclude": ["harness"],         # drop canonical Projects entries by id
    "projects": [                            # replace the Projects entries
        {"title": "Project | Context | Dates", "bullets": ["..."]}
    ],
    "skills": [{"label": "Row", "text": "..."}],   # replace the skill rows
    "skills_heading": "Skills",              # rename "Technical Skills"
    "education": [                           # replace the Education entries
        {"title": "Program | School | Dates", "bullets": ["..."]}
    ]
  }
Never add a skill/tool/cert the canonical data does not support. Surgical only.

"leadership_include" switches on a canonical Leadership entry marked "optional": true,
by id. Those entries are real and documented, they just aren't relevant to most JDs, so
they stay off unless the employer or the role makes them relevant (ea_kc for the EA,
nonprofit, and AI-policy lane). Nothing here is invented; the entry already exists.

"leadership" is a full replacement for the Leadership and Community section, for roles
where community/nonprofit work carries the application instead of sitting at the bottom
as garnish (the EA / policy / research lane). Entries must be truthful and already
documented in [[Claude Reference]]; this hook reorders and surfaces, it does not invent.
Per that note, never use it to tie Guild of the Rose to security, IT, or technical claims.

"projects" holds personal technical work (apps, security research, agent tooling) that
belongs next to the jobs rather than under community work. "projects_exclude" drops an
entry by id when a JD gives it no weight and the page budget needs the lines back.

"skills", "skills_heading" and "education" are for out-of-field roles (a store or front
desk job), where the canonical IT rows bury the relevant lines. They select and reword
what the canonical data supports; they do not add to it.

title_suffix is for TRUTHFUL context only, never for retitling. Its one sanctioned
use is noting why a role ended, and only on applications with no cover letter field
(the letter is the better venue when one exists). Off by default; leave it out.
"""
import argparse, datetime, html, json, os, subprocess, sys, tempfile
from pathlib import Path
from typing import cast

HERE = Path(__file__).resolve().parent
DATA = HERE / "data" / "resume_data.json"
DOWNLOADS = Path.home() / "Downloads"

# Make a generated PDF look like a normal Word export rather than a browser print.
HUMAN_PRODUCER = "Microsoft® Word for Microsoft 365"

RESUME_CSS = """
  @page { size: letter; margin: 0.75in; }
  * { box-sizing: border-box; }
  body { font-family: Arial, Helvetica, sans-serif; font-size: 10.5pt; line-height: 1.32; color: #000; margin: 0; }
  h1 { font-size: 25pt; font-weight: 700; text-align: center; margin: 0 0 3px 0; letter-spacing: .3px; }
  .contact { text-align: center; font-size: 10pt; margin: 0 0 14px 0; }
  h2 { font-size: 12.5pt; font-weight: 700; text-transform: uppercase; margin: 14px 0 5px 0; letter-spacing: .3px; }
  p { margin: 0 0 7px 0; }
  .role { font-weight: 700; margin: 8px 0 3px 0; }
  .role-note { font-style: italic; margin: -2px 0 3px 0; }
  h2, .role, .role-note { break-after: avoid; }
  li { break-inside: avoid; }
  ul { margin: 0 0 6px 0; padding-left: 20px; }
  li { margin: 0 0 4px 0; }
  .skill { margin: 0 0 4px 0; }
  .inprog { font-style: italic; margin: 0 0 6px 0; }
"""

COVER_CSS = """
  @page { size: letter; margin: 1in; }
  body { font-family: Arial, Helvetica, sans-serif; font-size: 11pt; line-height: 1.4; color: #000; margin: 0; }
  .name { font-size: 15pt; font-weight: 700; margin: 0 0 2px 0; }
  .contact { font-size: 10.5pt; margin: 0 0 16px 0; }
  p { margin: 0 0 11px 0; }
"""


def esc(s):
    return html.escape(str(s), quote=False)


def _ul(bullets):
    return "<ul>" + "".join(f"<li>{esc(b)}</li>" for b in bullets) + "</ul>"


def _with_suffix(title, suffix):
    """Attach an opt-in note to a role line, after the employer.

    Role lines are "Title | Employer | Dates", so a plain append would strand the
    note after the dates. Falls back to appending if the line isn't that shape.
    """
    if not suffix:
        return title
    parts = title.split(" | ")
    if len(parts) < 3:
        return title + suffix
    parts[1] += suffix
    return " | ".join(parts)


def _leadership(data, include):
    """Canonical Leadership entries, minus the opt-in ones this JD didn't ask for.

    An entry marked "optional": true stays off unless its id appears in the tailoring
    file's "leadership_include". That keeps community work in the canonical data (so it
    is never re-derived from scratch) while the default resume stays the length it was.
    """
    include = set(include)
    return [ld for ld in data.get("leadership", [])
            if not ld.get("optional") or ld.get("id") in include]


def resume_blocks(data, tailor):
    """The resume as an ordered list of (kind, *payload) blocks.

    One assembly step feeds both renderers (HTML for the PDF, python-docx for the
    editable Word file), so the two outputs cannot drift apart in content or order.
    Kinds: name, contact, h2, p, skill(label, text), role, note, ul(list), inprog.
    """
    summary = tailor.get("summary", data["summary"])
    skills_append = tailor.get("skills_append", {})
    exp_override = tailor.get("experience_bullets", {})
    title_suffix = tailor.get("title_suffix", {})

    b = [("name", data["name"]), ("contact", data["contact"]),
         ("p", summary)]  # no "Professional Summary" heading: its place says what it is

    # Technical Skills goes last (Alex, 2026-12-13): it is keyword coverage for the
    # ATS parser, not reading for a person, so it must not push Experience down.
    skills: list[tuple] = [("h2", tailor.get("skills_heading", "Technical Skills"))]
    for row in tailor.get("skills", data["skills"]):
        text = row["text"]
        extra = skills_append.get(row["label"])
        if extra:
            # Append truthful ATS synonyms as a clean trailing sentence (avoids
            # misreading them as items of whatever clause the row ended on).
            text = text.rstrip()
            if not text.endswith("."):
                text += "."
            extra = extra.strip()
            if not extra.endswith("."):
                extra += "."
            text = text + " " + extra
        skills.append(("skill", row["label"], text))

    experience: list[tuple] = [("h2", "Professional Experience")]
    for job in data["experience"]:
        experience.append(("role", _with_suffix(job["title"], title_suffix.get(job.get("id")))))
        if job.get("note"):
            experience.append(("note", job["note"]))
        experience.append(("ul", exp_override.get(job.get("id"), job["bullets"])))

    projects = tailor.get("projects") or [
        pr for pr in data.get("projects", [])
        if pr.get("id") not in set(tailor.get("projects_exclude", []))]
    project_blocks: list[tuple] = []
    if projects:
        project_blocks.append(("h2", "Projects"))
        for pr in projects:
            project_blocks += [("role", pr["title"]), ("ul", pr["bullets"])]

    # "projects_first": for a developer role the projects are the evidence, so they
    # go above the IT experience. The default order stays experience first.
    if tailor.get("projects_first"):
        b += project_blocks + experience
    else:
        b += experience + project_blocks

    b.append(("h2", "Education and Certifications"))
    if data.get("education_inprogress"):
        b.append(("inprog", data["education_inprogress"]))
    for ed in tailor.get("education", data["education"]):
        b += [("role", ed["title"]), ("ul", ed["bullets"])]

    leadership = tailor.get("leadership") or _leadership(data, tailor.get("leadership_include", []))
    if leadership:
        b.append(("h2", "Leadership and Community"))
        for ld in leadership:
            b += [("role", ld["title"]), ("ul", ld["bullets"])]
    return b + skills


def build_resume_html(data, tailor):
    tags = {"name": '<h1>{}</h1>', "contact": '<div class="contact">{}</div>',
            "h2": "<h2>{}</h2>", "p": "<p>{}</p>", "role": '<div class="role">{}</div>',
            "note": '<div class="role-note">{}</div>', "inprog": '<p class="inprog">{}</p>'}
    parts = [f'<!DOCTYPE html><html><head><meta charset="utf-8"><style>{RESUME_CSS}</style></head><body>']
    for kind, *payload in resume_blocks(data, tailor):
        if kind == "skill":
            parts.append(f'<div class="skill"><b>{esc(payload[0])}:</b> {esc(payload[1])}</div>')
        elif kind == "ul":
            parts.append(_ul(payload[0]))
        else:
            parts.append(tags[kind].format(esc(payload[0])))
    parts.append("</body></html>")
    return "\n".join(parts)


def build_resume_docx(data, tailor, out_path, title, author="Alex Hedtke"):
    """Write the resume as an editable Word file with real Word styles.

    Mirrors RESUME_CSS: US Letter, 0.75in margins, Arial 10.5pt, bold uppercase
    section headings, Word's own List Bullet style (so bullets stay editable
    list items, not typed glyphs). Single column, no tables, ATS-safe.
    """
    from docx import Document
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.oxml.ns import qn
    from docx.shared import Inches, Pt
    from docx.styles.style import ParagraphStyle  # noqa: F401 (named in the cast below)

    doc = Document()
    sec = doc.sections[0]
    sec.page_width, sec.page_height = Inches(8.5), Inches(11)
    for side in ("left_margin", "right_margin", "top_margin", "bottom_margin"):
        setattr(sec, side, Inches(0.75))

    def font(style, size, bold=None):
        style.font.name = "Arial"
        rfonts = style.element.rPr.rFonts
        # Title/Heading styles point at the theme font; drop that so Arial wins.
        for attr in ("asciiTheme", "hAnsiTheme", "eastAsiaTheme", "cstheme"):
            rfonts.attrib.pop(qn(f"w:{attr}"), None)
        for attr in ("ascii", "hAnsi", "eastAsia", "cs"):
            rfonts.set(qn(f"w:{attr}"), "Arial")
        style.font.size = Pt(size)
        if bold is not None:
            style.font.bold = bold

    def pstyle(name) -> "ParagraphStyle":
        return cast("ParagraphStyle", doc.styles[name])

    normal = pstyle("Normal")
    font(normal, 10.5)
    normal.paragraph_format.space_after = Pt(4)
    normal.paragraph_format.line_spacing = 1.1
    for name, size in (("Title", 25), ("Heading 1", 12.5)):
        st = pstyle(name)
        font(st, size, bold=True)
        st.font.color.rgb = None
        st.font.all_caps = name == "Heading 1"
    title_st = pstyle("Title")
    title_st.paragraph_format.alignment = WD_ALIGN_PARAGRAPH.CENTER
    title_st.paragraph_format.space_after = Pt(2)
    # Word's Title style ships a bottom border; a resume header has none.
    tpPr = title_st.element.pPr
    if tpPr is not None and tpPr.find(qn("w:pBdr")) is not None:
        tpPr.remove(tpPr.find(qn("w:pBdr")))
    h1 = pstyle("Heading 1").paragraph_format
    h1.space_before, h1.space_after = Pt(11), Pt(4)
    bullet = pstyle("List Bullet")
    font(bullet, 10.5)
    bullet.paragraph_format.space_after = Pt(3)

    for kind, *payload in resume_blocks(data, tailor):
        if kind == "name":
            doc.add_paragraph(payload[0], style="Title")
        elif kind == "contact":
            p = doc.add_paragraph(payload[0])
            p.alignment = WD_ALIGN_PARAGRAPH.CENTER
            p.paragraph_format.space_after = Pt(8)
            p.runs[0].font.size = Pt(10)
        elif kind == "h2":
            doc.add_paragraph(payload[0], style="Heading 1")
        elif kind == "skill":
            p = doc.add_paragraph()
            p.add_run(payload[0] + ": ").bold = True
            p.add_run(payload[1])
            p.paragraph_format.space_after = Pt(3)
        elif kind == "role":
            p = doc.add_paragraph()
            p.add_run(payload[0]).bold = True
            p.paragraph_format.space_before = Pt(5)
            p.paragraph_format.space_after = Pt(2)
            p.paragraph_format.keep_with_next = True
        elif kind in ("note", "inprog"):
            p = doc.add_paragraph()
            p.add_run(payload[0]).italic = True
            p.paragraph_format.space_after = Pt(2)
            p.paragraph_format.keep_with_next = kind == "note"
        elif kind == "ul":
            for item in payload[0]:
                doc.add_paragraph(item, style="List Bullet")
        else:
            doc.add_paragraph(payload[0])

    cp = doc.core_properties
    cp.title, cp.author, cp.last_modified_by = title, author, author
    cp.comments = cp.subject = cp.keywords = ""
    doc.save(out_path)


def build_cover_html(data, body_md, company):
    # body_md = the letter from the date line down (author controls greeting/sign-off).
    blocks = [b.strip() for b in body_md.strip().split("\n\n") if b.strip()]
    body = "\n".join(f"<p>{esc(b).replace(chr(10), '<br>')}</p>" for b in blocks)
    return (
        f'<!DOCTYPE html><html><head><meta charset="utf-8"><style>{COVER_CSS}</style></head><body>'
        f'<div class="name">{esc(data["name"])}</div>'
        f'<div class="contact">{esc(data["contact"])}</div>'
        f"{body}</body></html>"
    )


def render_pdf(html_str, out_path, title, author="Alex Hedtke"):
    """Render HTML to PDF (Playwright), then scrub metadata + linearize (qpdf)."""
    from playwright.sync_api import sync_playwright

    with tempfile.NamedTemporaryFile("w", suffix=".html", delete=False, encoding="utf-8") as f:
        f.write(html_str)
        html_path = f.name
    raw_pdf = out_path + ".raw"
    try:
        with sync_playwright() as p:
            b = p.chromium.launch()
            pg = b.new_page()
            pg.goto("file://" + html_path)
            pg.wait_for_load_state("networkidle")
            pg.pdf(path=raw_pdf, format="Letter", print_background=True,
                   prefer_css_page_size=True)
            b.close()
        _clean_metadata(raw_pdf, out_path, title, author)
    finally:
        for p_ in (html_path, raw_pdf):
            try:
                os.remove(p_)
            except OSError:
                pass


def _clean_metadata(src, dst, title, author):
    import pypdf

    reader = pypdf.PdfReader(src)
    writer = pypdf.PdfWriter(clone_from=reader)
    # Drop the Skia/PDF + HeadlessChrome DocInfo, write a human word-processor story.
    now = datetime.datetime.now()
    stamp = "D:" + now.strftime("%Y%m%d%H%M%S") + "-05'00'"
    writer.add_metadata({
        "/Title": title,
        "/Author": author,
        "/Creator": HUMAN_PRODUCER,
        "/Producer": HUMAN_PRODUCER,
        "/Subject": "",
        "/Keywords": "",
        "/CreationDate": stamp,
        "/ModDate": stamp,
    })
    # Remove the XMP packet (parallel metadata mirror) so it can't contradict DocInfo.
    try:
        if "/Metadata" in writer._root_object:  # noqa: SLF001 (pypdf has no public API to drop the XMP packet)
            del writer._root_object["/Metadata"]  # noqa: SLF001
    except Exception:
        pass
    tmp = dst + ".tmp"
    with open(tmp, "wb") as fh:
        writer.write(fh)
    # qpdf full-rewrite (linearize) drops orphaned objects and old byte ranges.
    try:
        subprocess.run(["qpdf", "--linearize", tmp, dst], check=True,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        os.remove(tmp)
    except (subprocess.CalledProcessError, FileNotFoundError):
        os.replace(tmp, dst)  # qpdf missing: still better than the raw print


# Alex, 2026-10-09: a resume is never more than two pages, a cover letter never more than one.
MAX_PAGES = {"resume": 2, "cover": 1}


def _check_pages(path, kind):
    import pypdf
    n = len(pypdf.PdfReader(path).pages)
    if n > MAX_PAGES[kind]:
        sys.exit(f"FAIL: {path} is {n} pages; a {kind} must be at most {MAX_PAGES[kind]}. Trim the tailoring and rebuild.")


def _verify(path):
    import pypdf
    m = pypdf.PdfReader(path).metadata or {}
    return {k: m.get(k) for k in ("/Title", "/Author", "/Creator", "/Producer")}


def _factcheck(args, path, company):
    """Run factcheck.py; a figure in neither the data nor the JD stops the build."""
    if args.no_factcheck:
        return
    cmd = [sys.executable, str(HERE / "factcheck.py"), str(path), "--company", company or "",
           "--title", args.role, "--data", str(DATA)]
    if args.jd:
        cmd += ["--jd", args.jd]
    r = subprocess.run(cmd, capture_output=True, text=True)
    print(r.stdout.rstrip())
    if r.returncode != 0:
        sys.exit("FAIL: factcheck found a figure the resume data does not support. Fix the text, add the "
                 "fact to data/facts.md (gitignored), or pass --no-factcheck.")


def main():
    ap = argparse.ArgumentParser(description="Build Alex's resume / cover-letter PDFs with clean metadata.")
    sub = ap.add_subparsers(dest="cmd", required=True)

    pr = sub.add_parser("resume", help="Build a resume (canonical or tailored).")
    pr.add_argument("--tailor", help="Path to a tailoring JSON (surgical overrides).")
    pr.add_argument("--out", help="Output path (default ~/Downloads/Alex_Hedtke_Resume[_Tag].pdf|.docx).")
    pr.add_argument("--docx", action="store_true",
                    help="Write an editable Word file instead of a PDF (same content, Word styles).")

    pc = sub.add_parser("cover", help="Build a cover letter from a markdown body.")
    pc.add_argument("--md", required=True, help="Markdown file: letter from the date line down.")
    pc.add_argument("--company", required=True, help="Company name (for the PDF title).")
    pc.add_argument("--tag", required=True, help="Short company tag for the filename.")
    pc.add_argument("--out", help="Output PDF path (default ~/Downloads/Alex_Hedtke_Cover_Letter_Tag.pdf).")
    for p in (pr, pc):
        p.add_argument("--jd", help="JD text file; enables the fact check against it")
        p.add_argument("--role", default="", help="role title, allowed in the fact check")
        p.add_argument("--no-factcheck", action="store_true", help="skip factcheck.py")

    args = ap.parse_args()
    data = json.loads(DATA.read_text(encoding="utf-8"))

    if args.cmd == "resume":
        tailor = {}
        if args.tailor:
            tailor = json.loads(Path(args.tailor).read_text(encoding="utf-8"))
        tag = tailor.get("tag")
        if args.tailor:
            _factcheck(args, args.tailor, tag or "")
        ext = "docx" if args.docx else "pdf"
        out = args.out or str(DOWNLOADS / (f"Alex_Hedtke_Resume_{tag}.{ext}" if tag else f"Alex_Hedtke_Resume.{ext}"))
        title = f"Resume - {data['name']}"
        if args.docx:
            build_resume_docx(data, tailor, out, title)
            print(f"Resume (editable) -> {out}")
            return
        render_pdf(build_resume_html(data, tailor), out, title)
        print(f"Resume -> {out}\n  metadata: {_verify(out)}")
        _check_pages(out, "resume")

    elif args.cmd == "cover":
        body = Path(args.md).read_text(encoding="utf-8")
        _factcheck(args, args.md, args.company)
        out = args.out or str(DOWNLOADS / f"Alex_Hedtke_Cover_Letter_{args.tag}.pdf")
        title = f"Cover Letter - {data['name']}"
        render_pdf(build_cover_html(data, body, args.company), out, title)
        print(f"Cover letter -> {out}\n  metadata: {_verify(out)}")
        _check_pages(out, "cover")


if __name__ == "__main__":
    main()
