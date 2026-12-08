#!/usr/bin/env python3
"""fivetools: keep the self-hosted 5etools server 2014-only, and install its homebrew.

Usage:
  fivetools init [--mirror PATH] [--site PATH]
  fivetools update [--offline]
  fivetools status
  fivetools strip-2024 [--dry-run] [--offline] [--force]
  fivetools restore
  fivetools test
  fivetools smoke [--base URL]
  fivetools sw
  fivetools brew search TERM
  fivetools brew add TERM_OR_REPO_PATH [--as FILE] [--allow-2024]
  fivetools brew list

Two checkouts: the mirror (~/My Drive/5etools) stays upstream for the tools that need all of the
data, and the site ($FIVETOOLS_SITE, or ~/Documents/5etools-2014) is a clone of it that this tool
strips and the server serves. Read README.md in this folder for the procedures.

INVARIANTS
- Only a site that `init` made is changed: every command that writes needs the site marker file,
  so the mirror (or any other checkout) is never stripped by mistake.
- strip-2024 always starts from the upstream commit. It restores the files it owns from git HEAD,
  then strips, so two runs give the same result. `update` restores, moves the site to the
  mirror's commit, then strips.
- strip-2024 refuses local edits in the files it owns, unless the marker file shows that the
  edits are its own, or --force is given.
- The only homebrew files this tool writes are homebrew/index.json and the files that
  `brew add` downloads. It never deletes a brew.
- Each command that changes a served file (strip-2024, restore, brew add) then rebuilds sw.js.
  The site's service worker serves files from the browser's cache by content hash, so a browser
  keeps the old files until sw.js changes.
- Every network call has a timeout and a generic User-Agent, with no personal identity in it.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import NoReturn

HERE = Path(__file__).resolve().parent
STRIP_JS = HERE / "strip-2024.mjs"
TEST_JS = HERE / "run-site-test.mjs"
CACHE = HERE / ".cache"
DEFAULT_MIRROR = Path.home() / "My Drive" / "5etools"
DEFAULT_SITE = Path.home() / "Documents" / "5etools-2014"
SITE_MARKER = ".fivetools-site.json"
MARKER = ".fivetools-strip.json"
BREW_LEDGER = ".fivetools-brews.json"
HOMEBREW_RAW = "https://raw.githubusercontent.com/TheGiddyLimit/homebrew/master/"
USER_AGENT = "exobrain-harness/1.0 (+https://github.com/BaesTheorem/exobrain-harness)"
NET_TIMEOUT = 60

# Files that strip-2024 changes. restore puts these back to git HEAD.
OWNED = [
    "data",
    "search",
    "js/parser.js",
    "js/utils-config/utils-config-registry.js",
    "js/navigation.js",
    "js/render.js",
    "js/utils-brew/utils-brew-content-migrator.js",
    "js/utils-brew/utils-brew-base.js",
    "js/lootgen/lootgen-ui.js",
    "js/bestiary.js",
]

# Site tests that must pass after the strip. All of them pass on unmodified upstream data.
SITE_TESTS = ["test-tags", "test-json", "test-misc", "test-multisource", "test-adventure-book-contents"]
# Run and reported, but not a gate: the Foundry data feeds only the Plutonium importer, never the site.
# Upstream defines some scale values (for example the Martial Arts die) only on the 2024 classes,
# and 2014 subclass features use them, so this test fails once the 2024 classes are gone.
INFO_TESTS = ["test-foundry"]

# (file, pattern, replacement, why). Each pattern must match exactly once in the upstream file.
JS_PATCHES = [
    (
        "js/parser.js",
        r"Parser\.SOURCES_LEGACY_WOTC = new Set\(\[[^\]]*\]\);",
        "Parser.SOURCES_LEGACY_WOTC = new Set([]); // fivetools strip-2024: no 2024 books, so nothing is legacy",
        "The 2014 core books are not 'legacy' once the 2024 books are gone. The search bar hides legacy results by default.",
    ),
    (
        "js/utils-config/utils-config-registry.js",
        r"default: SITE_STYLE__ONE,(\s*)values: \[\s*SITE_STYLE__CLASSIC,\s*SITE_STYLE__ONE,\s*\],",
        "default: SITE_STYLE__CLASSIC, // fivetools strip-2024: one style only\n\t\t\tvalues: [SITE_STYLE__CLASSIC],",
        "Only the 2014 style is left. A browser that saved the 2024 style resets to it on load, and the 2024 style also "
        "rewrote 2014 species and backgrounds for 2024 rules.",
    ),
    (
        "js/render.js",
        r'if \(curBaseItem\.edition === "classic"\) return false;',
        'if (curBaseItem.edition === "classic") return curGenericVariant.edition !== "one"; // fivetools strip-2024',
        "Magic variants with no edition (Hellfire Weapon, most homebrew) were built only on the 2024 base weapons; "
        "build them on the 2014 base weapons.",
    ),
    (
        "js/navigation.js",
        r"\n[ \t]*this\._addElement_li\(\{keyPath: \[NavBar\._CAT_REFERENCES\], page: \"bastions\.html\", aText: \"Bastions\"\}\);",
        "",
        "Bastions exist only in the 2024 DMG, so the menu entry points at an empty page.",
    ),
    (
        "js/utils-brew/utils-brew-content-migrator.js",
        r"if \(sc\.source !== Parser\.SRC_XPHB && sc\.classSource === Parser\.SRC_PHB\) return true;\s*"
        r"if \(sc\.className === \"Artificer\" && sc\.source !== Parser\.SRC_EFA && sc\.classSource === Parser\.SRC_TCE\) return true;",
        "// fivetools strip-2024: the 2024 classes are gone, so homebrew subclasses get no 2024 copies",
        "The homebrew loader copied every homebrew subclass onto the 2024 classes. With those classes gone, "
        "each copy raised an error on the classes page.",
    ),
    (
        "js/utils-brew/utils-brew-content-migrator.js",
        r"this\._mutMakeCompatible_spell_classProp\(\{json, prop: \"fromClassList\"\}\);\s*"
        r"this\._mutMakeCompatible_spell_classProp\(\{json, prop: \"fromClassListVariant\"\}\);",
        "return false; // fivetools strip-2024: no 2024 classes to add to homebrew spell lists",
        "The homebrew loader added the 2024 classes to the class list of each homebrew spell.",
    ),
    (
        "js/utils-brew/utils-brew-base.js",
        r"const cpyBrews = MiscUtil\.copyFast\(\[\s*\.\.\.await this\.pGetBrew\(\{lockToken\}\),\s*"
        r"\.\.\.this\._brewsTemp,\s*\]\);",
        "const cpyBrews = MiscUtil.copyFast([\n\t\t\t...await this.pGetBrew({lockToken}),\n\t\t\t...this._brewsTemp,\n"
        "\t\t].filter(brew => brew?.body?._meta?.edition !== SITE_STYLE__ONE)); "
        "// fivetools strip-2024: no 2024-edition homebrew",
        "A browser can keep 2024-edition homebrew that it saved before the strip. Some of it names 2024 books as "
        "dependencies, the site cannot load them, and the first failure made the site drop every homebrew, the "
        "server's own files included. The brew stays in the Manage Homebrew list, where it can be deleted, but it "
        "no longer loads.",
    ),
    (
        "js/lootgen/lootgen-ui.js",
        r"this\._generators = \[\s*this\._generatorFindTreasure24,",
        "this._generators = [ // fivetools strip-2024: no 2024 DMG treasure generator",
        "The Loot Generator opened on 'Adventure Rewards by CR ('24)', the 2024 DMG treasure rules.",
    ),
    (
        "js/lootgen/lootgen-ui.js",
        r"(?s)\n[ \t]*\[this\._generatorFindTreasure24\.identifier\]: new TabUiUtil\.TabMeta\(\{.*?\n[ \t]*\}\),",
        "",
        "Removes the tab of that generator.",
    ),
    (
        "js/lootgen/lootgen-ui.js",
        r'const tablesMagicItemsXdmg = await \["Arcana", "Armaments", "Implements", "Relics"\]',
        "const tablesMagicItemsXdmg = await [/* fivetools strip-2024: no 2024 DMG magic item themes */]",
        "The Loot Tables tab listed the 2024 DMG magic item themes, and their tables are gone.",
    ),
    (
        "js/bestiary.js",
        r"rulesComps: \[\s*rulesOne,",
        "rulesComps: [ // fivetools strip-2024: no 2024 DMG encounter rules",
        "The encounter builder used the 2024 DMG encounter rules by default.",
    ),
]

# The line in upstream's node/build-sw.mjs that puts all of img/ (11 GB) in the service worker's
# runtime manifest. fivetools builds without it.
SW_IMG_GLOB = '"img/**/*", // matches all images'
SW_BUILD_TMP = "node/.fivetools-build-sw.mjs"

# Where the text scan permits a 2024 source code: (file, text just before the code; "" = anywhere).
SWEEP_ALLOW = [
    ("data/changelog.json", ""),  # the site's release notes name the 2024 books
    # 14 Heroes' Feast recipes (2014) have pictures that 5etools keeps in the image folder of the
    # 2024 Deck of Many Morsels.
    ("data/fluff-recipes.json", "decks/"),
    ("search/index-foundry.json", "decks/"),
]


def die(msg: str, code: int = 2) -> NoReturn:
    print(f"fivetools: {msg}", file=sys.stderr)
    sys.exit(code)


def get_root(write: bool = True) -> Path:
    """The site checkout. A command that writes needs the marker that `init` leaves."""
    root = Path(os.environ.get("FIVETOOLS_SITE") or DEFAULT_SITE).expanduser()
    pkg = root / "package.json"
    if not pkg.exists() or json.loads(pkg.read_text()).get("name") != "5etools":
        die(f"{root} is not a 5etools checkout (run `fivetools init`, or set FIVETOOLS_SITE)")
    if write and not (root / SITE_MARKER).exists():
        die(f"{root} has no {SITE_MARKER}, so it is not a site that `fivetools init` made. "
            "This tool does not change other checkouts.")
    return root


def run(cmd: list[str], cwd: Path | None = None, check: bool = True, capture: bool = False) -> subprocess.CompletedProcess:
    proc = subprocess.run(cmd, cwd=cwd, text=True, capture_output=capture)
    if check and proc.returncode != 0:
        tail = (proc.stdout or "")[-2000:] + (proc.stderr or "")[-2000:] if capture else ""
        die(f"command failed ({proc.returncode}): {' '.join(cmd)}\n{tail}", 1)
    return proc


def run_to_file(cmd: list[str], cwd: Path, env: dict | None = None) -> tuple[int, str]:
    """Runs cmd with stdout+stderr to a temp file and returns (exit code, output).

    The 5etools tests end with process.exit(), which cuts off output still queued for a pipe;
    a file receives it all.
    """
    with tempfile.TemporaryFile(mode="w+", encoding="utf-8") as fh:
        code = subprocess.run(cmd, cwd=cwd, env=env, stdout=fh, stderr=subprocess.STDOUT).returncode
        fh.seek(0)
        return code, fh.read()


def git(root: Path, *args: str) -> str:
    return run(["git", "-C", str(root), *args], capture=True).stdout


def owned_changes(root: Path) -> list[str]:
    out = git(root, "status", "--porcelain", "--untracked-files=all", "--", *OWNED)
    return [line for line in out.splitlines() if line.strip()]


def write_atomic(path: Path, text: str) -> None:
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(text)
    os.chmod(tmp, 0o644)
    os.replace(tmp, path)


def ensure_git_exclude(root: Path, *names: str) -> None:
    exclude = root / ".git" / "info" / "exclude"
    lines = exclude.read_text().splitlines() if exclude.exists() else []
    missing = [f"/{n}" for n in names if f"/{n}" not in lines]
    if missing:
        write_atomic(exclude, "\n".join([*lines, *missing]) + "\n")


def fetch(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=NET_TIMEOUT) as resp:
        return resp.read()


# ------------------------------------------------------------------ homebrew repo index


def homebrew_index(offline: bool = False) -> dict | None:
    """{"sources": {sourceJson: "dir/file.json"}, "meta": {"file.json": {...}}}; cached copy when offline."""
    cache = CACHE / "homebrew-index.json"
    if not offline:
        try:
            idx = {
                "fetchedAt": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "sources": json.loads(fetch(HOMEBREW_RAW + "_generated/index-sources.json")),
                "meta": json.loads(fetch(HOMEBREW_RAW + "_generated/index-meta.json")),
            }
            CACHE.mkdir(exist_ok=True)
            write_atomic(cache, json.dumps(idx))
            return idx
        except (urllib.error.URLError, TimeoutError, ValueError) as e:
            print(f"fivetools: homebrew index not reachable ({e}); using the cached copy if there is one")
    if cache.exists():
        return json.loads(cache.read_text())
    return None


def brew_edition_flag(idx: dict, repo_path: str) -> int | None:
    meta = idx["meta"].get(repo_path.split("/", 1)[-1])
    return meta.get("e") if meta else None


def brew_2024_sources(idx: dict) -> list[str]:
    """Source codes of 2024-edition brews in the homebrew repo (file flag e=1), minus sources named as 2014."""
    out = []
    for src, repo_path in idx["sources"].items():
        if brew_edition_flag(idx, repo_path) == 1 and not re.search(r"(?:^|[^0-9])(?:20)?14$", src):
            out.append(src)
    return sorted(out)


def partnered_editions(root: Path, idx: dict) -> dict[str, str]:
    """Edition of each source in the partnered search index: "one" (2024) or "classic".

    The homebrew repo flags editions per file, and one file can hold a 2014 and a 2024 source
    (Crooked Moon has TCM'14 and TCM'24). An explicit 2014/2024 mark in the source's own name
    or abbreviation wins over the file flag.
    """
    m = json.loads((root / "search" / "index-partnered.json").read_text())["m"]
    abv = {ix: a for a, ix in m.get("sA", {}).items()}
    full = {ix: f for f, ix in m.get("sF", {}).items()}
    files = {k.lower(): v for k, v in idx["sources"].items()}
    out = {}
    for src, ix in m["s"].items():
        name, ab = full.get(ix, ""), abv.get(ix, "")
        repo_path = files.get(src.lower())
        flag = brew_edition_flag(idx, repo_path) if repo_path else None
        if "2014" in name or ab.endswith("'14"):
            out[src] = "classic"
        elif "2024" in name or ab.endswith("'24") or flag == 1:
            out[src] = "one"
        else:
            out[src] = "classic"
    return out


# ------------------------------------------------------------------ service worker


def esbuild_env(root: Path) -> dict[str, str]:
    """Environment that lets the build run esbuild's native binary.

    Google Drive keeps no execute bits, so the binary in node_modules/@esbuild/ cannot run from a
    checkout in Drive. A copy of the same binary in .cache/ with mode 755 runs, and
    ESBUILD_BINARY_PATH points esbuild at it. The copy has the same version, which esbuild checks.
    """
    arch = {"x86_64": "x64", "aarch64": "arm64"}.get(platform.machine(), platform.machine())
    pkg = root / "node_modules" / "@esbuild" / f"{sys.platform}-{arch}"
    binary = pkg / "bin" / "esbuild"
    if not binary.exists() or os.access(binary, os.X_OK):
        return {}
    version = json.loads((pkg / "package.json").read_text())["version"]
    dest = CACHE / f"esbuild-{version}" / "esbuild"
    if not dest.exists():
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_name("esbuild.tmp")
        shutil.copyfile(binary, tmp)  # data only: no Drive or quarantine attributes
        os.chmod(tmp, 0o755)
        os.replace(tmp, dest)
    return {"ESBUILD_BINARY_PATH": str(dest)}


def rebuild_service_worker(root: Path) -> str:
    """Rebuilds sw.js so that a browser with the site's service worker loads the changed files.

    The service worker serves each page, script and data file from the browser's cache, keyed by
    the file's hash at the last build of sw.js. A changed file stays invisible in that browser
    until sw.js is built again; the new sw.js then takes over on the next page load and the site
    asks for a reload. This runs upstream's node/build-sw.mjs with one change: img/ is left out of
    the runtime manifest, so the build does not read 11 GB of images. Images then load from the
    server.
    """
    # Always build: each page loads sw-injector.js, and a browser that registered the worker
    # keeps the old one (and its cache) while sw.js is missing.
    src = (root / "node" / "build-sw.mjs").read_text(encoding="utf-8")
    if src.count(SW_IMG_GLOB) != 1:
        die("node/build-sw.mjs changed upstream: the img/ glob is not in it exactly once", 1)
    ensure_git_exclude(root, SW_BUILD_TMP)
    tmp = root / SW_BUILD_TMP
    write_atomic(tmp, src.replace(SW_IMG_GLOB, ""))
    try:
        code, out = run_to_file(["node", SW_BUILD_TMP, "prod"], cwd=root, env=os.environ | esbuild_env(root))
    finally:
        tmp.unlink(missing_ok=True)
    if code != 0:
        die(f"service worker build failed ({code}):\n{out[-2000:]}", 1)
    return "rebuilt sw.js; a browser that has the site open shows an update notice, then a reload loads the new files"


def cmd_sw(_args: argparse.Namespace) -> None:
    print(rebuild_service_worker(get_root()))


# ------------------------------------------------------------------ site setup

PRE_COMMIT_HOOK = """#!/bin/sh
echo "fivetools: this checkout is a generated site (2024 content stripped). Never commit here;" >&2
echo "commit to the mirror or upstream, then run: fivetools update" >&2
exit 1
"""


def cmd_init(args: argparse.Namespace) -> None:
    mirror = Path(args.mirror).expanduser()
    site = Path(args.site or os.environ.get("FIVETOOLS_SITE") or DEFAULT_SITE).expanduser()
    if not (mirror / ".git").exists():
        die(f"{mirror} is not a git checkout")
    if site.exists() and any(site.iterdir()):
        die(f"{site} exists and is not empty")
    commit = git(mirror, "rev-parse", "HEAD").strip()
    # --shared: the objects stay in the mirror, so the clone costs only its working files.
    run(["git", "clone", "--quiet", "--shared", "--no-checkout", str(mirror), str(site)])
    git(site, "checkout", "--quiet", "--detach", commit)
    # Large or generated folders that git does not hold: link them to the mirror's copies.
    for name in ("img", "node_modules"):
        if (mirror / name).exists():
            (site / name).symlink_to(mirror / name)
    # The mirror's homebrew: the brews named in its index, and the index.
    index = json.loads((mirror / "homebrew" / "index.json").read_text())
    for name in index.get("toImport", []):
        if (mirror / "homebrew" / name).exists():
            shutil.copyfile(mirror / "homebrew" / name, site / "homebrew" / name)
    shutil.copyfile(mirror / "homebrew" / "index.json", site / "homebrew" / "index.json")
    hook = site / ".git" / "hooks" / "pre-commit"
    hook.write_text(PRE_COMMIT_HOOK)
    hook.chmod(0o755)
    ensure_git_exclude(site, SITE_MARKER, MARKER, BREW_LEDGER, "img", "node_modules")
    write_atomic(site / SITE_MARKER, json.dumps({
        "tool": "fivetools init",
        "mirror": str(mirror).replace(str(Path.home()), "~", 1),  # the server can serve this file
        "createdAt": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "commit": commit,
    }, indent="\t") + "\n")
    print(f"made {site} from {mirror} at {commit[:7]}; homebrew: {index.get('toImport', [])}")
    print("next: FIVETOOLS_SITE unset (or set to it), run `fivetools strip-2024`, then serve this folder")


def cmd_update(args: argparse.Namespace) -> None:
    root = get_root()
    git(root, "fetch", "--quiet", "origin")
    target = git(root, "rev-parse", "origin/HEAD").strip()  # the mirror's checked-out branch
    head = git(root, "rev-parse", "HEAD").strip()
    if target == head and (root / MARKER).exists():
        print(f"site is at the mirror's commit {head[:7]} already; running the strip again")
    restore_owned(root)
    to_import = move_site(root, target)
    print(f"site moved {head[:7]} -> {target[:7]}; homebrew kept: {to_import}")
    cmd_strip(argparse.Namespace(dry_run=False, offline=args.offline, force=False))


def move_site(root: Path, target: str) -> list[str]:
    """Checks out target, detached, and keeps the brew list. Returns the list.

    homebrew/index.json is tracked and holds the brew list (toImport). If upstream changed the file
    between the two commits, git refuses the checkout over the local change. Thus the file goes back
    to HEAD first, and the list goes into the target's version after the checkout. The brew files
    are untracked and stay.
    """
    index_path = root / "homebrew" / "index.json"
    to_import = json.loads(index_path.read_text()).get("toImport", [])
    git(root, "checkout", "--quiet", "HEAD", "--", "homebrew/index.json")
    git(root, "checkout", "--quiet", "--detach", target)
    index = json.loads(index_path.read_text())
    index["toImport"] = to_import
    write_atomic(index_path, json.dumps(index, indent="\t", ensure_ascii=False) + "\n")
    return to_import


# ------------------------------------------------------------------ strip-2024


def restore_owned(root: Path) -> None:
    git(root, "checkout", "HEAD", "--", *OWNED)
    leftover = owned_changes(root)
    if leftover:
        die("restore left changes in owned paths:\n  " + "\n  ".join(leftover[:20]), 1)


def apply_js_patches(root: Path) -> list[str]:
    done = []
    for rel, pattern, repl, why in JS_PATCHES:
        path = root / rel
        text = path.read_text(encoding="utf-8")
        hits = len(re.findall(pattern, text))
        if hits != 1:
            die(f"patch target changed upstream: {rel} matched {hits} times, expected 1 ({why})", 1)
        write_atomic(path, re.sub(pattern, lambda _m, r=repl: r, text))
        done.append(f"{rel}: {why}")
    return done


def node_strip(root: Path, write: bool, report: Path, editions: Path | None) -> dict:
    cmd = ["node", str(STRIP_JS), str(root), "--report", str(report)]
    if write:
        cmd.append("--write")
    if editions:
        cmd += ["--partnered-editions", str(editions)]
    proc = run(cmd, capture=True)
    print(proc.stdout.rstrip())
    return json.loads(report.read_text())


def schema_failures(root: Path) -> list[tuple[str, str, str]]:
    """(file, instancePath, keyword) for each error in the log that test-json writes on a failure."""
    log = root / "test" / "temp" / "test-json.error.log"
    out = []
    for block in log.read_text().split("\n\n=====\n\n") if log.exists() else []:
        fname, _, body = block.partition("\n")
        try:
            errs = json.loads(body)
        except ValueError:
            out.append((fname, "?", "unparsed"))
            continue
        out += [(fname, e.get("instancePath", ""), e.get("keyword", "")) for e in errs]
    return out


def token_sweep(root: Path, sources: list[str]) -> list[tuple[str, int, str]]:
    """(file, hits, first hit in context) for each file that still names a 2024 source.

    A plain text search, independent of the rules in strip-2024.mjs: each 2024 source code as a
    whole word in any case, so it finds "XPHB", "attack_xphb" and "decks/HFDoMM/..." alike. It reads
    every JSON file under data/ and search/, and each brew in homebrew/index.json.
    """
    alt = "|".join(re.escape(s) for s in sorted(sources, key=len, reverse=True))
    pat = re.compile(rf"(?<![A-Za-z0-9])(?:{alt})(?![A-Za-z0-9])", re.IGNORECASE)
    files = [p for sub in ("data", "search") for p in sorted((root / sub).rglob("*.json"))]
    index = root / "homebrew" / "index.json"
    if index.exists():
        files += [root / "homebrew" / n for n in json.loads(index.read_text()).get("toImport", [])]
    out = []
    for path in files:
        rel = path.relative_to(root).as_posix()
        if not path.exists():
            continue
        allowed = [before for f, before in SWEEP_ALLOW if f == rel]
        text = path.read_text(encoding="utf-8")
        hits = [m for m in pat.finditer(text)
                if not any(text[max(0, m.start() - 40):m.start()].endswith(b) for b in allowed)]
        if hits:
            m = hits[0]
            out.append((rel, len(hits), text[max(0, m.start() - 60):m.end() + 40].replace("\n", " ")))
    return out


def print_sweep(sweep: list[tuple[str, int, str]]) -> None:
    print(f"2024 text sweep: {'CLEAN' if not sweep else f'{len(sweep)} files still name a 2024 source'}")
    for rel, n, ctx in sweep[:20]:
        print(f"    {n:6} {rel}  ::  {ctx}")


def run_site_tests(root: Path, emptied: list[dict]) -> list[tuple[str, bool, bool, str]]:
    """(name, passed, is_gate, log tail). emptied = the strip's emptiedProps: lists it left empty on purpose."""
    expected = {(e["file"], f"/{e['prop']}", "minItems") for e in emptied}
    results = []
    for name in SITE_TESTS + INFO_TESTS:
        env = os.environ | {"FAIL_SLOW": "1"}  # test-json stops at the first failure without it
        cmd = ["node", "test/test-tags.js"] if name == "test-tags" else ["node", str(TEST_JS), str(root), name]
        log = root / "test" / "temp" / "test-json.error.log"
        if name == "test-json":
            log.unlink(missing_ok=True)
        code, output = run_to_file(cmd, cwd=root, env=env)
        tail = "\n".join(output.strip().splitlines()[-25:])
        ok = code == 0
        if name == "test-json" and not ok:
            fails = schema_failures(root)
            unexpected = [f for f in fails if f not in expected]
            if fails and not unexpected:
                ok = True
                tail = "accepted: " + ", ".join(sorted({f"{f[0]} {f[1]} is empty" for f in fails}))
            else:
                tail = f"{len(unexpected)} unexpected schema errors, first ones:\n" + "\n".join(map(str, unexpected[:15]))
        results.append((name, ok, name in SITE_TESTS, tail))
    return results


def print_tests(tests: list[tuple[str, bool, bool, str]]) -> bool:
    """Prints the results; returns True when every gate passed."""
    for name, ok, is_gate, tail in tests:
        label = ("PASS" if ok else "FAIL") if is_gate else ("info" if ok else "info-FAIL")
        print(f"  {label:9} {name}")
        if not ok or tail.startswith("accepted"):
            print("    " + tail.replace("\n", "\n    "))
    return all(ok for _, ok, is_gate, _ in tests if is_gate)


def cmd_strip(args: argparse.Namespace) -> None:
    root = get_root()
    CACHE.mkdir(exist_ok=True)
    report = CACHE / "last-strip-report.json"
    marker = root / MARKER

    if args.dry_run:
        rep = node_strip(root, write=False, report=report, editions=None)
        state = "stripped" if marker.exists() else "upstream"
        print(f"dry run on the {state} tree; nothing written. Full report: {report}")
        if rep["totals"]["residue"]:
            sys.exit(1)
        return

    changes = owned_changes(root)
    if changes and not marker.exists() and not args.force:
        die("local edits in files this tool owns, and no strip marker. Look at them first:\n  "
            + "\n  ".join(changes[:20]) + "\nRun again with --force to overwrite them with the upstream versions.")
    if changes:
        print(f"restoring {len(changes)} owned paths to the upstream commit first")
        restore_owned(root)

    idx = homebrew_index(offline=args.offline)
    editions_path = None
    if idx:
        editions = partnered_editions(root, idx)
        editions_path = CACHE / "partnered-editions.json"
        write_atomic(editions_path, json.dumps(editions, indent=1, sort_keys=True))
    else:
        print("fivetools: WARNING: no homebrew index, so 2024 partnered books stay in the search bar")

    rep = node_strip(root, write=True, report=report, editions=editions_path)
    patches = apply_js_patches(root)
    print("patched:\n  " + "\n  ".join(patches))

    print("regenerating search index and generated data with 5etools' own generators")
    run(["node", "node/generate-all.js"], cwd=root, capture=True)
    print(rebuild_service_worker(root))

    check_report = CACHE / "last-check-report.json"
    check = node_strip(root, write=False, report=check_report, editions=editions_path)
    totals = check["totals"]
    sweep = token_sweep(root, rep["sources2024"])
    is_clean = not any(totals.values()) and not sweep
    tests = run_site_tests(root, rep["emptiedProps"])

    head = git(root, "rev-parse", "--short", "HEAD").strip()
    version = json.loads((root / "package.json").read_text()).get("version")
    ensure_git_exclude(root, MARKER, BREW_LEDGER)
    write_atomic(marker, json.dumps({
        "tool": "fivetools strip-2024",
        "strippedAt": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "upstream": {"version": version, "commit": head},
        "sources2024": rep["sources2024"],
        "removed": rep["totals"] | {
            "reprintedAs": rep["reprintedAsRemoved"],
            "sourceRefs": rep["sourceRefsRemoved"],
            "tagsUnlinked": rep["tagsUnlinked"],
            "embeddedBlocks": rep["embeddedRemoved"],
            "spellListEntries": rep["spellListEntriesRemoved"],
            "redirects": rep["redirectsRemoved"],
            "partneredSearchEntries": rep["partneredEntriesRemoved"],
        },
        "partneredSourcesRemoved": rep["partneredSourcesRemoved"],
        "partneredFilter": bool(editions_path),
        "jsPatches": patches,
        "afterCheck": {"residueFree": is_clean, "totals": totals, "tokenSweep": [f"{r} ({n})" for r, n, _ in sweep]},
        "emptiedProps": rep["emptiedProps"],
        "siteTests": {name: ok for name, ok, _, _ in tests},
    }, indent="\t") + "\n")

    print(f"\n5etools {version} ({head}): removed {rep['totals']['entitiesRemoved']} entities, "
          f"deleted {rep['totals']['filesDeleted']} files, unlinked {rep['reprintedAsRemoved']} reprint refs")
    print(f"re-scan after regeneration: {'CLEAN' if not any(totals.values()) else 'NOT CLEAN ' + json.dumps(totals)}")
    print_sweep(sweep)
    if not print_tests(tests) or not is_clean:
        print("fivetools: checks failed; `fivetools restore` puts the upstream files back")
        sys.exit(1)


def cmd_restore(_args: argparse.Namespace) -> None:
    root = get_root()
    restore_owned(root)
    (root / MARKER).unlink(missing_ok=True)
    print(f"restored {', '.join(OWNED)} to {git(root, 'rev-parse', '--short', 'HEAD').strip()}; homebrew/ untouched")
    print(rebuild_service_worker(root))


def cmd_test(_args: argparse.Namespace) -> None:
    root = get_root(write=False)
    CACHE.mkdir(exist_ok=True)
    marker = root / MARKER
    emptied = json.loads(marker.read_text()).get("emptiedProps", []) if marker.exists() else []
    rep = node_strip(root, write=False, report=CACHE / "last-check-report.json", editions=None)
    sweep = token_sweep(root, rep["sources2024"])
    is_clean = not any(rep["totals"].values()) and not sweep
    print(f"2024 residue scan: {'CLEAN' if not any(rep['totals'].values()) else json.dumps(rep['totals'])}")
    print_sweep(sweep)
    if not print_tests(run_site_tests(root, emptied)) or not is_clean:
        sys.exit(1)


def cmd_smoke(args: argparse.Namespace) -> None:
    import smoke  # same folder; needs Playwright with Chromium

    root = get_root(write=False)
    marker = root / MARKER
    if not marker.exists():
        die("no strip marker: run strip-2024 first")
    mk = json.loads(marker.read_text())
    sources = [*mk["sources2024"], *mk.get("partneredSourcesRemoved", [])]
    fails = smoke.run(args.base.rstrip("/"), sources, smoke.brew_checks(root))
    for line in fails:
        print(f"  FAIL {line}")
    print("smoke: PASS" if not fails else f"smoke: {len(fails)} failures")
    if fails:
        sys.exit(1)


def cmd_status(_args: argparse.Namespace) -> None:
    root = get_root(write=False)
    version = json.loads((root / "package.json").read_text()).get("version")
    head = git(root, "log", "-1", "--date=format:%Y-%m-%d", "--format=%h %ad %s").strip()
    print(f"root: {root}\nupstream: {version} ({head})")
    marker = root / MARKER
    if marker.exists():
        mk = json.loads(marker.read_text())
        same = mk["upstream"]["commit"] == git(root, "rev-parse", "--short", "HEAD").strip()
        print(f"2024 strip: applied {mk['strippedAt']} to {mk['upstream']['version']}"
              f"{'' if same else ' (OLDER COMMIT: run strip-2024 again)'}; residue-free={mk['afterCheck']['residueFree']}")
    else:
        print("2024 strip: NOT applied (the 2024 books are live)")
    print(f"owned paths with changes: {len(owned_changes(root))}")
    brews = list_brews(root)
    print(f"homebrew ({len(brews)}):")
    for b in brews:
        print(f"  {b['file']}: {b['label']}")


# ------------------------------------------------------------------ homebrew


def slug_filename(repo_path: str) -> str:
    stem = Path(repo_path).stem
    stem = re.sub(r"[^A-Za-z0-9]+", "-", stem.replace("'", "")).strip("-")
    return f"{stem}.json"


def list_brews(root: Path) -> list[dict]:
    index = json.loads((root / "homebrew" / "index.json").read_text())
    ledger = json.loads((root / BREW_LEDGER).read_text()) if (root / BREW_LEDGER).exists() else {}
    out = []
    for name in index.get("toImport", []):
        path = root / "homebrew" / name
        if not path.exists():
            out.append({"file": name, "label": "MISSING FILE"})
            continue
        meta = json.loads(path.read_text(encoding="utf-8")).get("_meta", {})
        srcs = ", ".join(f"{s.get('abbreviation')} ({s.get('full')})" for s in meta.get("sources", []))
        edition = meta.get("edition", "classic")
        origin = ledger.get(name, {}).get("repoPath", "local")
        out.append({"file": name, "label": f"{srcs}; edition={edition}; from {origin}"})
    return out


def cmd_brew_list(_args: argparse.Namespace) -> None:
    for b in list_brews(get_root(write=False)):
        print(f"{b['file']}: {b['label']}")


def search_brews(idx: dict, term: str) -> list[tuple[str, dict]]:
    term_l = term.lower()
    hits = {}
    for repo_path in set(idx["sources"].values()):
        meta = idx["meta"].get(repo_path.split("/", 1)[-1], {})
        hay = " ".join([repo_path, *meta.get("n", []), *meta.get("a", [])]).lower()
        if term_l in hay:
            hits[repo_path] = meta
    return sorted(hits.items())


def describe(meta: dict) -> str:
    edition = "2024" if meta.get("e") == 1 else "2014"
    status = f", {meta['s']}" if meta.get("s") else ""
    return f"{'; '.join(meta.get('n', []))} [{', '.join(meta.get('a', []))}] edition={edition}{status}"


def cmd_brew_search(args: argparse.Namespace) -> None:
    idx = homebrew_index()
    if not idx:
        die("homebrew index not reachable and no cached copy")
    for repo_path, meta in search_brews(idx, args.term):
        print(f"{repo_path}\n    {describe(meta)}")


# Link tags whose target is a list entry of a brew, by tag name: the brew property that holds the target.
_TAG_PROP = {"spell": "spell", "feat": "feat", "creature": "monster", "item": "item", "race": "race",
             "background": "background", "class": "class", "subclass": "subclass", "optfeature": "optionalfeature",
             "deity": "deity", "reward": "reward", "table": "table", "card": "card", "deck": "deck"}


def extract_part(brew: dict, parts: list[str]) -> tuple[dict, list[str], list[str]]:
    """The 2014 part of a brew file that holds two editions of one book (each edition a separate source).

    Keeps the entries of the sources in parts, and moves each reference to another source of the file onto
    the part when the part has an entry of that name. An entry that the part names but has only in the other
    source (a feat, for example) is copied into the part, unless it is a monster or a _copy. Returns the brew, the copied
    entries and the other sources; the 2024 strip then treats those sources as 2024 and unlinks what is left.
    Links to a book or adventure of the other part become plain text, and filter links move to the part."""
    meta = brew["_meta"]
    keep = {s.lower() for s in parts}
    srcs = [s["json"] for s in meta["sources"]]
    if not keep <= {s.lower() for s in srcs}:
        die(f"--part {parts}: the brew has the sources {srcs}")
    drop = [s for s in srcs if s.lower() not in keep]
    part = next(s for s in srcs if s.lower() in keep)
    lists = {k: v for k, v in brew.items() if k != "_meta" and isinstance(v, list)}
    kept = {k: [e for e in v if not (isinstance(e, dict) and str(e.get("source", "")).lower() not in keep
                                     and e.get("source") is not None)] for k, v in lists.items()}
    other = {(k, str(e.get("name", "")).lower()): e for k, v in lists.items() for e in v
             if isinstance(e, dict) and str(e.get("source", "")).lower() in {d.lower() for d in drop}}
    drop_re = "|".join(re.escape(d) for d in drop)
    ref_re = re.compile(r"\{@(\w+) ([^|}]+)\|(" + drop_re + r")\b", re.I)
    key_re = re.compile(r"^([^|]+)\|(" + drop_re + r")$", re.I)
    gone_ids = {str(e.get("id", "")).lower() for (k, _), e in other.items() if k in ("book", "adventure")} - {""}
    doc_re = re.compile(r"\{@(book|adventure) ([^|}]*)\|([^|}]*)((?:\|[^|}]*)*)\}")
    filter_re = re.compile(r"(\{@filter [^}]*source=)(" + drop_re + r")\b", re.I)
    pulled: list[str] = []

    def has(prop: str, name: str) -> bool:
        return any(str(e.get("name", "")).lower() == name.lower() for e in kept.get(prop, []) if isinstance(e, dict))

    def pull(prop: str, name: str) -> bool:
        if has(prop, name):
            return True
        ent = other.get((prop, name.lower()))
        if not ent or "_copy" in ent or prop == "monster":  # stat blocks of the other part follow its rules
            return False
        kept.setdefault(prop, []).append({**json.loads(json.dumps(ent)), "source": part})
        pulled.append(f"{prop} {ent['name']}")
        return True

    def fix(text: str, prop_hint: str | None) -> str:
        m = key_re.match(text)
        if m and prop_hint and pull(prop_hint, m.group(1)):
            return f"{m.group(1)}|{part}"
        text = doc_re.sub(lambda m: (m.group(4).split("|")[-1] if m.group(4).count("|") >= 3 else m.group(2))
                          if m.group(3).lower() in gone_ids else m.group(0), text)
        text = filter_re.sub(lambda m: m.group(1) + part.lower(), text)
        return ref_re.sub(lambda m: f"{{@{m.group(1)} {m.group(2)}|{part}" if m.group(1).lower() in _TAG_PROP
                          and pull(_TAG_PROP[m.group(1).lower()], m.group(2)) else m.group(0), text)

    hint = {"feats": "feat", "subclassSpells": "spell", "additionalSpells": "spell", "spells": "spell"}

    def walk(node, prop_hint=None):
        if isinstance(node, str):
            return fix(node, prop_hint)
        if isinstance(node, list):
            return [walk(x, prop_hint) for x in node]
        if isinstance(node, dict):
            return {fix(k, prop_hint): v if k == "reprintedAs" else walk(v, hint.get(k, prop_hint))
                    for k, v in node.items()}
        return node

    done = 0
    while True:  # pulled entries can name further entries of the other source
        for prop in list(kept):
            kept[prop] = [walk(e) for e in kept[prop]]
        if len(pulled) == done:
            break
        done = len(pulled)
    new_meta = {**meta, "sources": [s for s in meta["sources"] if s["json"].lower() in keep], "edition": "classic"}
    for key in ("dependencies", "includes"):
        deps = {k: v for k, v in (meta.get(key) or {}).items() if kept.get(k)}
        if deps:
            new_meta[key] = deps
        else:
            new_meta.pop(key, None)
    if meta.get("internalCopies"):
        new_meta["internalCopies"] = [k for k in meta["internalCopies"] if kept.get(k)] or None
        if not new_meta["internalCopies"]:
            del new_meta["internalCopies"]
    out = {"_meta": new_meta, **{k: v for k, v in kept.items() if v}}
    return out, pulled, drop


def cmd_brew_add(args: argparse.Namespace) -> None:
    root = get_root()
    idx = homebrew_index()
    if not idx:
        die("homebrew index not reachable and no cached copy")
    if args.term.endswith(".json") and args.term in set(idx["sources"].values()):
        repo_path = args.term
    else:
        hits = search_brews(idx, args.term)
        if len(hits) != 1:
            for p, m in hits:
                print(f"{p}\n    {describe(m)}")
            die(f"{len(hits)} brews match {args.term!r}; give the exact repo path from the list")
        repo_path = hits[0][0]

    url = HOMEBREW_RAW + urllib.parse.quote(repo_path)
    raw = fetch(url)
    brew = json.loads(raw)  # parsed as data only; never executed
    meta = brew.get("_meta") or {}
    if not meta.get("sources"):
        die(f"{repo_path} has no _meta.sources, so 5etools would hide it")
    dropped: list[str] = []
    if args.part:
        brew, pulled, dropped = extract_part(brew, args.part)
        meta = brew["_meta"]
        raw = json.dumps(brew, ensure_ascii=False, indent="\t").encode("utf-8")
        print(f"kept the part {args.part}; entries copied in from the other part: {pulled or 'none'}")
    edition = meta.get("edition", "classic")
    if edition != "classic" and not args.allow_2024:
        die(f"{repo_path} is a 2024-edition brew (edition={edition}). Use --allow-2024 to install it anyway.")
    for dep_kind in ("dependencies", "includes"):
        if meta.get(dep_kind):
            print(f"fivetools: NOTE: {repo_path} lists {dep_kind}: {json.dumps(meta[dep_kind])}")

    name = args.as_name or slug_filename(repo_path)
    if " " in name or not name.endswith(".json"):
        die("the file name must end in .json and have no spaces (the local loader cannot fetch spaces)")

    # Strip 2024 references from the brew before it goes live. A 2014 brew often names its 2024
    # edition in reprintedAs, and the site then hides every entry as "Reprinted".
    with tempfile.TemporaryDirectory(prefix="fivetools-brew-") as tmpdir:
        staged = Path(tmpdir) / name
        staged.write_bytes(raw)
        brew_report = Path(tmpdir) / "report.json"
        extra = ",".join([*(s for s in brew_2024_sources(idx) if s not in {src.get("json") for src in meta["sources"]}),
                          *dropped])
        run(["node", str(STRIP_JS), str(root), "--brew", str(staged), "--extra-2024", extra,
             "--write", "--report", str(brew_report)], capture=True)
        strip = json.loads(brew_report.read_text())
        if strip["residue"]:
            print(f"fivetools: NOTE: {len(strip['residue'])} 2024 references left in the brew, first: {strip['residue'][0]}")
        dest = root / "homebrew" / name
        write_atomic(dest, staged.read_text(encoding="utf-8"))
    print(f"2024 strip on the brew: {strip['reprintedAsRemoved']} reprint links, {strip['tagsUnlinked']} tags, "
          f"{sum(strip['entitiesRemoved'].values())} entries removed")

    index_path = root / "homebrew" / "index.json"
    index = json.loads(index_path.read_text())
    if name not in index.setdefault("toImport", []):
        index["toImport"].append(name)
        write_atomic(index_path, json.dumps(index, indent="\t", ensure_ascii=False) + "\n")

    ledger_path = root / BREW_LEDGER
    ledger = json.loads(ledger_path.read_text()) if ledger_path.exists() else {}
    ledger[name] = {
        "repoPath": repo_path,
        "url": url,
        "installedAt": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "dateLastModified": meta.get("dateLastModified"),
        "edition": edition,
        "part": args.part or None,
        "sources": [s.get("json") for s in meta["sources"]],
        "strip2024": {k: strip[k] for k in ("reprintedAsRemoved", "tagsUnlinked", "entitiesRemoved", "embeddedRemoved")},
    }
    write_atomic(ledger_path, json.dumps(ledger, indent="\t") + "\n")
    ensure_git_exclude(root, MARKER, BREW_LEDGER)

    brew = json.loads(dest.read_text(encoding="utf-8"))
    counts = {k: len(v) for k, v in brew.items() if k != "_meta" and isinstance(v, list)}
    srcs = brew["_meta"]["sources"]
    print(f"installed homebrew/{name} ({dest.stat().st_size // 1024} KB): {'; '.join(s.get('full', s['json']) for s in srcs)} "
          f"[{', '.join(s.get('abbreviation', '') for s in srcs)}] edition={brew['_meta'].get('edition', 'classic')}")
    print(f"contents: {json.dumps(counts)}")
    print(f"external links that do not resolve: {len(brew_external_missing(root, name, meta))}")
    print(rebuild_service_worker(root))


def brew_external_missing(root: Path, name: str, meta: dict) -> list[str]:
    """Links from the brew to site content that do not resolve.

    test-tags in --skip-non-additional mode does not index the brew's own entries, so it reports
    every link inside the brew as missing. Those are dropped here; what is left is a real problem.
    """
    own = {str(s.get("json", "")).lower() for s in meta.get("sources", [])}
    _code, output = run_to_file(
        ["node", "test/test-tags.js", "--file-additional", f"homebrew/{name}", "--skip-non-additional"], cwd=root,
    )
    out = []
    for line in output.splitlines():
        if not line.startswith("Missing link"):
            continue
        m = re.search(r'evaluates to "[^"#]*#[^"]*_([^"_]+)"', line)
        if m and m.group(1).lower() in own:
            continue
        out.append(line)
    for line in out[:15]:
        print(f"  {line[:220]}")
    return out


# ------------------------------------------------------------------ main


def main() -> None:
    ap = argparse.ArgumentParser(prog="fivetools", description=(__doc__ or "").split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    ip = sub.add_parser("init", help="make the site: a clone of the mirror that this tool strips")
    ip.add_argument("--mirror", default=str(DEFAULT_MIRROR))
    ip.add_argument("--site", default=None, help="default: $FIVETOOLS_SITE or ~/Documents/5etools-2014")
    ip.set_defaults(fn=cmd_init)
    up = sub.add_parser("update", help="move the site to the mirror's commit, then strip-2024")
    up.add_argument("--offline", action="store_true", help="use the cached homebrew index")
    up.set_defaults(fn=cmd_update)
    sub.add_parser("status").set_defaults(fn=cmd_status)
    sp = sub.add_parser("strip-2024")
    sp.add_argument("--dry-run", action="store_true")
    sp.add_argument("--offline", action="store_true", help="use the cached homebrew index")
    sp.add_argument("--force", action="store_true", help="overwrite unknown local edits in owned files")
    sp.set_defaults(fn=cmd_strip)
    sub.add_parser("restore").set_defaults(fn=cmd_restore)
    sub.add_parser("test").set_defaults(fn=cmd_test)
    sub.add_parser("sw", help="rebuild the service worker after a manual change to served files").set_defaults(fn=cmd_sw)
    sm = sub.add_parser("smoke", help="browser check of a running server (headless)")
    sm.add_argument("--base", default="http://localhost:5050")
    sm.set_defaults(fn=cmd_smoke)
    bp = sub.add_parser("brew").add_subparsers(dest="brew_cmd", required=True)
    bs = bp.add_parser("search")
    bs.add_argument("term")
    bs.set_defaults(fn=cmd_brew_search)
    ba = bp.add_parser("add")
    ba.add_argument("term")
    ba.add_argument("--as", dest="as_name")
    ba.add_argument("--allow-2024", action="store_true")
    ba.add_argument("--part", action="append", metavar="SOURCE",
                    help="keep only the entries of this source (repeatable): the 2014 part of a file with two editions")
    ba.set_defaults(fn=cmd_brew_add)
    bp.add_parser("list").set_defaults(fn=cmd_brew_list)
    args = ap.parse_args()
    if shutil.which("node") is None:
        die("node is not on PATH")
    args.fn(args)


if __name__ == "__main__":
    main()
