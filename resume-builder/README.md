# resume-builder

Reusable PDF builder for Alex's resume and cover letters. Replaces hand-rebuilding
the HTML/CSS every time a resume is tailored to a JD.

## Why
Tailoring used to mean re-authoring a one-off HTML file. Now:
- Canonical resume content lives in `data/resume_data.json` (single source of truth).
- Per-JD tweaks live in a small `tailoring/<company>.json` (surgical overrides only).
- `build.py` renders a layout-stable PDF and **scrubs the metadata** so it doesn't
  carry the `Skia/PDF` + `HeadlessChrome` fingerprint a raw Chrome/Playwright print
  leaves (Title becomes "Resume - Alex Hedtke", Author "Alex Hedtke", Producer a
  normal word-processor string).

## Usage
```bash
cd "Exobrain harness/resume-builder"

# Canonical resume -> ~/Downloads/Alex_Hedtke_Resume.pdf
python3 build.py resume

# Tailored resume -> ~/Downloads/Alex_Hedtke_Resume_ACME.pdf
python3 build.py resume --tailor tailoring/acme.json

# Editable Word file (same content and order) -> ~/Downloads/Alex_Hedtke_Resume.docx
# Works with --tailor too. For forms that want a .docx, or for edits by hand.
python3 build.py resume --docx

# Cover letter (markdown = letter from the date line down)
python3 build.py cover --md tailoring/acme_cover.md --company "Acme Corp" --tag ACME

# Job-search convention (Alex 2026-06-24): for a real application, write the PDF
# straight into that listing's dedicated folder instead of Downloads, via --out:
python3 build.py resume --tailor tailoring/acme.json \
  --out "/Users/alexhedtke/Exobrain/Projects/Get new job/Job Listings/Acme Corp - <Role>/Alex_Hedtke_Resume_ACME.pdf"
```
`--out <path>` overrides the default `~/Downloads/` destination for either subcommand.
The `/job-search` skill owns the per-listing folder convention; the builder just
writes wherever `--out` points (default stays Downloads for ad-hoc one-offs).
Requires: `playwright` (chromium), `pypdf`, `qpdf`. `--docx` also needs `python-docx`.

### Cover letter markdown: start at the date line, end at the name

`build.py cover` renders a **letterhead automatically** from the `name` and
`contact` fields in `data/resume_data.json` (see `build.py:165`). It does this
unconditionally, on every cover letter.

So the `.md` you pass to `--md` must contain only the letter itself, from the date
line down, and its signature block should be **the name alone**:

```markdown
Best,
Alex Hedtke
```

**Do not put the contact line (phone / email / LinkedIn / GitHub) in the signature.**
The letterhead already carries it, and repeating it prints the whole block twice on a
one-page letter. `tailoring/example_cover.md` shows the correct shape.

## Tailoring schema (`tailoring/<company>.json`, all keys optional)
```json
{
  "tag": "ACME",
  "summary": "...override summary (KEEP the tenure-first opener)...",
  "skills_append": { "Security": "Additional focus on <truthful ATS keywords>." },
  "experience_bullets": { "job1": ["reordered / polished bullet", "..."] },
  "title_suffix": { "job1": " (contract ended)" },
  "leadership_include": ["ea_kc"],
  "projects_exclude": ["project1"],
  "projects_first": true
}
```
`projects_first` puts Projects above Professional Experience, for developer roles where the projects carry the evidence.

Job ids for `experience_bullets` and `title_suffix` are the `id` fields in `data/resume_data.json` (e.g. `job1`, `job2`).

Canonical experience entries can carry an optional `"note"` string. It prints in italics on its own line under the role line, for employment context such as a contract-to-hire conversion. It lives in `data/resume_data.json`, so every build shows it.

`leadership_include` switches on a canonical Leadership entry carrying `"optional": true`,
by id. Those entries are real and documented, they are just irrelevant to most JDs, so they
stay off unless the employer or the role makes them relevant. Currently: `ea_kc` (Effective
Altruism Kansas City) for the EA / nonprofit / AI-policy lane. This adds nothing new, it only
reveals what the canonical data already holds, so the surgical-tailoring rules still hold.
It costs about four lines, so trim bullets elsewhere to keep the two-page layout.

`skills`, `skills_heading` and `education` replace those sections for an out-of-field role
(a store or front desk job), where the canonical IT rows bury the relevant lines. Select and
reword what the canonical data supports; do not add to it.

Section order: summary (no heading), Experience, Projects, Education, Leadership, then Technical Skills
last (it is ATS keyword coverage, not reading for a person).

Canonical `projects` entries (personal apps, security research, agent tooling) print in a
Projects section between Experience and Education. `projects_exclude` drops one by id when a
JD gives it no weight and the two-page budget needs the lines; `projects` replaces the list.

`title_suffix` is **off by default** and inserts a short note after the *employer*
on a role line (`Title | Employer<suffix> | Dates`), not at the end. Its one
sanctioned use is noting why a role ended, and only for applications with **no
cover letter field** -- when there is one, the letter is the better venue and the
resume should stay clean. Truthful context only, never retitling.

**Hard rules (from [[Claude Reference]] "Tailored Resumes"):** surgical edits only.
Never add a skill/tool/cert the canonical data doesn't support. Don't change titles,
dates, employers, or section structure. The summary must always open with
total tenure and enterprise tenure, taken from `resume_data.json`, followed by the
role-relevant focus.

## Page limits
`build.py` exits non-zero when a resume runs past **2 pages** or a cover letter past **1** (Alex, 2026-10-09). Trim the tailoring (summary, `skills_append`, bullet wording) until it passes; never ship the over-length PDF it leaves behind.

## ATS / AI-screening practices baked in
See the vault note **[[ATS & AI-Screening Playbook]]** (`Projects/Get new job/`).
The builder handles the document-side defenses automatically:
- Real selectable single-column text (the #1 ATS auto-fail is unparseable PDFs).
- Standard headings + fonts, no tables/columns/graphics/headers-footers.
- Clean DocInfo metadata + XMP packet removed + `qpdf --linearize` full rewrite.
- Human filename: `Alex_Hedtke_Resume[_Tag].pdf`.

What the builder does NOT do (still your job): the **prose**. Run `/de-ai` on any
tailored summary/bullets and on every cover letter so the writing keeps human
burstiness and no AI vocabulary. Keep tailoring truthful.

## Personal data (gitignored)
The harness repo is public, so the real resume content and PII are kept out of git:
- `data/resume_data.json` -- real canonical resume (name, contact, work history). **Gitignored.** Rebuild from `data/resume_data.example.json`.
- `tailoring/*.json` / `tailoring/*.md` -- real per-JD files. **Gitignored**, except `tailoring/example.json` and `tailoring/example_cover.md` which ship as templates.

To set up on a fresh machine: `cp data/resume_data.example.json data/resume_data.json` and fill it in (or restore from the daily backup, which is not size-limited and includes gitignored files).

## Updating the canonical resume
Edit `data/resume_data.json`. That is now the source of truth for the resume content
(the PDF at `Projects/Get new job/Alex_Hedtke_Resume.pdf` is a rendered artifact).
Regenerate with `python3 build.py resume`.
