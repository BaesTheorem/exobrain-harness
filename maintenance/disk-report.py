#!/usr/bin/env python3
"""Weekly disk report: where the space is, and whether the fixed leaks stay fixed.

Measures the buckets that filled the disk in 2026 (the uv cache, Drive folders
that hydrated, render frames, simulators, the harness tmp dir, Chrome versions
that wait for a relaunch, regenerable dirs) and the standing costs (backup
staging, Console data, models, Mail). Appends one JSON line per run to
history.jsonl and rewrites latest.json and latest.md (tmp + rename). The
session-start hook reads latest.json: the week-over-week delta, the fixed
buckets that regressed, and the Chrome relaunch that would free space.

A series with `fixed_since` has a baseline: its value in the first report on or
after that date. The series is REGRESSED when it exceeds the baseline by more
than `tol` GB. The tolerances are the normal between-sweep growth of each
bucket, so a regression means the weekly sweep stopped working, not that the
Mac was used.

Measurement is du, stat and df only; no Drive file is read, so nothing hydrates.
Run by maintenance/rotate-logs.sh after the weekly hygiene pass, or by hand:
    maintenance/disk-report.py [--dry-run] [--quiet]
Output: ~/Library/Application Support/exobrain/disk-report/
"""
from __future__ import annotations

import argparse
import datetime as dt
import glob
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

HOME = Path.home()
HARNESS = Path(__file__).resolve().parent.parent
OUT = HOME / "Library/Application Support/exobrain/disk-report"
DOCS = HOME / "Documents"
DRIVE = HOME / "My Drive"
STAGING = Path(os.environ.get("BACKUP_STAGING_DIR") or HOME / "Exobrain backup staging")
SSD_BACKUPS = Path("/Volumes/Extreme SSD/Exobrain backups")
GB = 1024 ** 3

# (key, label, fixed_since, tol_gb). Fixed series are REGRESSED when they exceed
# their baseline (the first report on or after fixed_since) by more than tol.
SERIES: list[tuple[str, str, str | None, float | None]] = [
    ("free", "Free space", None, None),
    ("uv", "uv cache (du; clones count twice)", "2026-12-01", 8.0),
    ("drive_unpinned", "Drive: local bytes in unpinned folders", "2026-12-01", 5.0),
    ("drive_local", "Drive: local bytes, all folders", None, None),
    ("staging", "Backup staging", None, None),
    ("frames_stale", "Render frames idle 14 d or more", "2026-12-01", 0.5),
    ("frames", "Render frames", None, None),
    ("sim_stale", "Simulators idle 30 d or more", "2026-12-01", 0.5),
    ("simulators", "Simulator device data", None, None),
    ("tmp_stale", "Harness tmp files over 21 d", "2026-12-01", 0.2),
    ("tmp", "Harness tmp", None, None),
    ("console", "Console data (chats)", None, None),
    ("chrome_pending", "Chrome: freed by a relaunch", None, None),
    ("chrome", "Chrome profile and caches", None, None),
    ("regenerable", "Regenerable dirs (venv, node_modules, build)", None, None),
    ("models", "Models", None, None),
    ("trash", "Trash", None, None),
    ("mail", "Mail", None, None),
    ("traces", "traces/data", None, None),
    ("caches", "~/Library/Caches", None, None),
]

MODEL_DIRS = [
    HARNESS / "mist-voice/models",
    DOCS / "mist-console/models",
    DOCS / "one-pace/whisper-models",
    Path("/opt/homebrew/share/whisper.cpp"),
    HOME / ".cache/huggingface",
    HOME / ".cache/torch",
    HOME / ".cache/whisper",
    HOME / ".cache/audio-separator",
    HOME / "Library/Application Support/audio-separator",
    Path("/tmp/audio-separator-models"),
]

PIN_RE = re.compile(r"pinned-decoration|ACTION_UNPIN:.* - YES")


def sh(*cmd: str, timeout: int = 120, both: bool = False) -> str:
    try:
        r = subprocess.run(list(cmd), capture_output=True, text=True, timeout=timeout, check=False,
                           errors="replace")
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return r.stdout + (r.stderr if both else "")


def du_gb(*paths: Path | str) -> float:
    """Allocated size of the paths that exist, in GB (du -sk)."""
    ps = [str(p) for p in paths if Path(p).exists()]
    if not ps:
        return 0.0
    kb = 0
    for line in sh("du", "-sk", *ps, timeout=900).splitlines():
        head = line.split("\t", 1)[0]
        if head.isdigit():
            kb += int(head)
    return round(kb / 1048576, 2)


def stat_sum(root: Path, find_args: list[str] | None = None) -> tuple[float, float, int]:
    """(local GB from blocks, logical GB from sizes, files) under root. stat
    never hydrates a Drive placeholder; a placeholder has 0 blocks."""
    try:
        found = subprocess.run(["find", str(root), *(find_args or []), "-type", "f", "-print0"],
                               capture_output=True, timeout=600, check=False).stdout
        if not found:
            return 0.0, 0.0, 0
        st = subprocess.run(["xargs", "-0", "stat", "-f", "%b %z"], input=found,
                            capture_output=True, timeout=600, check=False).stdout
    except (OSError, subprocess.TimeoutExpired):
        return 0.0, 0.0, 0
    blocks = size = n = 0
    for line in st.decode(errors="replace").splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[0].isdigit() and parts[1].isdigit():
            blocks += int(parts[0])
            size += int(parts[1])
            n += 1
    return round(blocks * 512 / GB, 2), round(size / GB, 2), n


def age_days(ts: float) -> float:
    return round((time.time() - ts) / 86400, 1)


def mtimes(d: Path) -> list[float]:
    out = []
    for root, _dirs, files in os.walk(d):
        for f in files:
            try:
                out.append((Path(root) / f).stat().st_mtime)
            except OSError:
                pass
    return out


def df() -> tuple[float, float, float]:
    for line in sh("df", "-k", "/System/Volumes/Data").splitlines()[1:]:
        p = line.split()
        if len(p) >= 4 and p[1].isdigit():
            return round(int(p[3]) / 1048576, 2), round(int(p[2]) / 1048576, 2), round(int(p[1]) / 1048576, 2)
    return 0.0, 0.0, 0.0


def uv() -> dict:
    root = HOME / ".cache/uv"
    envs = root / "environments-v2"
    return {
        "gb": du_gb(root),
        "environments": len(list(envs.iterdir())) if envs.is_dir() else 0,
        "resident_uv_processes": len(sh("pgrep", "-x", "uv").split()),
    }


def pinned(folder: Path) -> bool:
    return bool(PIN_RE.search(sh("fileproviderctl", "evaluate", str(folder), timeout=30, both=True)))


def drive() -> dict:
    if not DRIVE.is_dir():
        return {"mounted": False, "folders": [], "unpinned_local_gb": 0.0, "local_gb": 0.0}
    folders = []
    for entry in sorted(DRIVE.iterdir()):
        if entry.name.startswith(".") or not entry.is_dir():
            continue
        local, logical, files = stat_sum(entry)
        folders.append({"name": entry.name, "local_gb": local, "logical_gb": logical,
                        "files": files, "pinned": pinned(entry)})
    local, logical, files = stat_sum(DRIVE, ["-maxdepth", "1"])
    if files:
        folders.append({"name": "(files at the top level)", "local_gb": local, "logical_gb": logical,
                        "files": files, "pinned": False})
    folders.sort(key=lambda f: -f["local_gb"])
    return {
        "mounted": True,
        "folders": folders,
        "local_gb": round(sum(f["local_gb"] for f in folders), 2),
        "unpinned_local_gb": round(sum(f["local_gb"] for f in folders if not f["pinned"]), 2),
    }


def staging() -> dict:
    newest_age_h = None
    ledger = STAGING / "uploaded.log"
    if ledger.exists():
        lines = [ln for ln in ledger.read_text(errors="replace").splitlines() if ln.strip()]
        if lines:
            try:
                t = dt.datetime.fromisoformat(lines[-1].split("\t")[0])
                newest_age_h = round((dt.datetime.now() - t).total_seconds() / 3600, 1)
            except ValueError:
                pass
    return {
        "gb": du_gb(STAGING),
        "archives": len(list(STAGING.glob("exobrain-collective-*.tar.gz"))) if STAGING.is_dir() else 0,
        "ssd_present": SSD_BACKUPS.is_dir(),
        "newest_upload_age_h": newest_age_h,
    }


def frames() -> dict:
    dirs = []
    for d in sorted(glob.glob(str(DOCS / "claude-animation*" / "out" / "frames*"))):
        p = Path(d)
        if not p.is_dir():
            continue
        ts = mtimes(p)
        dirs.append({"dir": str(p.relative_to(DOCS)), "gb": du_gb(p),
                     "newest_age_d": age_days(max(ts)) if ts else None})
    return {
        "gb": round(sum(x["gb"] for x in dirs), 2),
        "stale_gb": round(sum(x["gb"] for x in dirs if x["newest_age_d"] is None or x["newest_age_d"] >= 14), 2),
        "dirs": dirs,
    }


def simulators() -> dict:
    try:
        data = json.loads(sh("xcrun", "simctl", "list", "devices", "-j", timeout=60))["devices"]
    except (ValueError, KeyError):
        data = {}
    now = dt.datetime.now(dt.timezone.utc)
    devices = []
    for runtime, devs in data.items():
        for d in devs:
            path = Path(d.get("dataPath") or "")
            age = None
            if d.get("lastBootedAt"):
                try:
                    booted = dt.datetime.fromisoformat(d["lastBootedAt"].replace("Z", "+00:00"))
                    age = round((now - booted).total_seconds() / 86400, 1)
                except ValueError:
                    age = None
            devices.append({"name": d.get("name"), "runtime": runtime.rsplit(".", 1)[-1],
                            "state": d.get("state"), "gb": du_gb(path) if path.is_dir() else 0.0,
                            "last_boot_age_d": age, "available": d.get("isAvailable", True)})
    stale = [x for x in devices if x["state"] == "Shutdown" and x["gb"] >= 0.1
             and (x["last_boot_age_d"] is None or x["last_boot_age_d"] >= 30)]
    return {
        "gb": round(sum(x["gb"] for x in devices), 2),
        "stale_gb": round(sum(x["gb"] for x in stale), 2),
        "devices": devices,
        "dyld_cache_gb": du_gb(HOME / "Library/Developer/CoreSimulator/Caches/dyld"),
        # The runtime disk images (Xcode 16+ keeps them as system assets); their
        # mounted Volumes/ would count the same bytes again.
        "runtimes_gb": du_gb("/System/Library/AssetsV2/com_apple_MobileAsset_iOSSimulatorRuntime",
                             "/Library/Developer/CoreSimulator/Images"),
    }


def tmp_dir() -> dict:
    t = HARNESS / "tmp"
    if not t.is_dir():
        return {"gb": 0.0, "stale_gb": 0.0, "oldest_age_d": None}
    stale_local, _logical, stale_files = stat_sum(t, ["-mtime", "+21"])
    ts = mtimes(t)
    return {"gb": du_gb(t), "stale_gb": stale_local, "stale_files": stale_files,
            "oldest_age_d": age_days(min(ts)) if ts else None}


def console() -> dict:
    d = DOCS / "mist-console/data"
    if not d.is_dir():
        return {"gb": 0.0}
    chats = list(d.glob("*.jsonl"))
    old = [p for p in chats if age_days(p.stat().st_mtime) > 30]
    return {"gb": du_gb(d), "chats": len(chats), "chats_over_30d": len(old),
            "chats_over_30d_gb": round(sum(p.stat().st_size for p in old) / GB, 2)}


def chrome() -> dict:
    versions_dir = Path("/Applications/Google Chrome.app/Contents/Frameworks/"
                        "Google Chrome Framework.framework/Versions")
    versions: list[str] = []
    current = None
    if versions_dir.is_dir():
        cur = versions_dir / "Current"
        current = os.path.basename(os.readlink(cur)) if cur.is_symlink() else None
        versions = sorted(p.name for p in versions_dir.iterdir() if p.name != "Current" and p.is_dir())
    old = [v for v in versions if v != current]
    old_gb = du_gb(*(versions_dir / v for v in old)) if old else 0.0
    clone_gb = du_gb(*glob.glob("/private/var/folders/*/*/X/com.google.Chrome.code_sign_clone"))
    profile = HOME / "Library/Application Support/Google/Chrome"
    cache = HOME / "Library/Caches/Google/Chrome"
    return {
        "gb": round(du_gb(profile) + du_gb(cache), 2),
        "profile_gb": du_gb(profile),
        "indexeddb_gb": du_gb(profile / "Default/IndexedDB"),
        "cache_gb": du_gb(cache),
        "updater_gb": du_gb(HOME / "Library/Application Support/Google/GoogleUpdater",
                            HOME / "Library/Google/GoogleUpdater"),
        "framework_versions": len(versions),
        "current_version": current,
        "old_versions_gb": old_gb,
        "code_sign_clone_gb": clone_gb,
        "pending_relaunch_gb": round(old_gb + clone_gb, 2),
        "running": bool(sh("pgrep", "-x", "Google Chrome").strip()),
    }


def regenerable() -> dict:
    names = (".venv", "venv", "node_modules", "build", "target", "DerivedData")
    tests: list[str] = []
    for n in names:
        tests += ["-o", "-name", n]
    out = sh("find", str(DOCS), "-maxdepth", "4", "-type", "d", "(", "-false", *tests, ")",
             "-prune", "-print", timeout=600)
    dirs = [p for p in out.splitlines() if p]
    sizes: dict[str, float] = {}
    if dirs:
        for line in sh("du", "-sk", *dirs, timeout=900).splitlines():
            kb, _, p = line.partition("\t")
            if kb.isdigit():
                sizes[p] = int(kb) / 1048576
    by_repo: dict[str, float] = {}
    for p, g in sizes.items():
        repo = Path(p).relative_to(DOCS).parts[0]
        by_repo[repo] = by_repo.get(repo, 0.0) + g
    top = []
    for repo, g in sorted(by_repo.items(), key=lambda kv: -kv[1])[:5]:
        last = sh("git", "-C", str(DOCS / repo), "log", "-1", "--format=%cs").strip() or None
        top.append({"repo": repo, "gb": round(g, 2), "last_commit": last})
    return {"gb": round(sum(by_repo.values()), 2), "dirs": len(sizes), "top": top,
            "xcode_derived_gb": du_gb(HOME / "Library/Developer/Xcode/DerivedData")}


def models() -> dict:
    found = [{"dir": str(p).replace(str(HOME), "~"), "gb": du_gb(p)} for p in MODEL_DIRS if p.exists()]
    return {"gb": round(sum(x["gb"] for x in found), 2), "dirs": found}


def caches() -> dict:
    brew_cache = sh("brew", "--cache").strip()
    return {
        "gb": du_gb(HOME / "Library/Caches"),
        "brew_gb": du_gb(brew_cache) if brew_cache else 0.0,
        "npm_gb": du_gb(HOME / ".npm/_cacache"),
        "pip_gb": du_gb(HOME / "Library/Caches/pip"),
        "dot_cache_gb": du_gb(HOME / ".cache"),
    }


def measure() -> dict:
    now = dt.datetime.now()
    free, used, size = df()
    d = {
        "free": free, "used": used, "size": size,
        "uv": uv(), "drive": drive(), "staging": staging(), "frames": frames(),
        "simulators": simulators(), "tmp": tmp_dir(), "console": console(), "chrome": chrome(),
        "regenerable": regenerable(), "models": models(),
        "trash": {"gb": du_gb(HOME / ".Trash")},
        "mail": {"gb": du_gb(HOME / "Library/Mail")},
        "traces": {"gb": du_gb(HARNESS / "traces/data")},
        "caches": caches(),
        "android": {"gb": du_gb(HOME / "Library/Android", HOME / ".android")},
        "homebrew": {"gb": du_gb("/opt/homebrew")},
    }
    series = {
        "free": free,
        "uv": d["uv"]["gb"],
        "drive_unpinned": d["drive"]["unpinned_local_gb"],
        "drive_local": d["drive"]["local_gb"],
        "staging": d["staging"]["gb"],
        "frames_stale": d["frames"]["stale_gb"],
        "frames": d["frames"]["gb"],
        "sim_stale": d["simulators"]["stale_gb"],
        "simulators": d["simulators"]["gb"],
        "tmp_stale": d["tmp"]["stale_gb"],
        "tmp": d["tmp"]["gb"],
        "console": d["console"]["gb"],
        "chrome_pending": d["chrome"]["pending_relaunch_gb"],
        "chrome": d["chrome"]["gb"],
        "regenerable": d["regenerable"]["gb"],
        "models": d["models"]["gb"],
        "trash": d["trash"]["gb"],
        "mail": d["mail"]["gb"],
        "traces": d["traces"]["gb"],
        "caches": d["caches"]["gb"],
    }
    return {"ts": now.isoformat(timespec="seconds"), "date": now.strftime("%Y-%m-%d"),
            "series": series, "detail": d}


def load_history() -> list[dict]:
    p = OUT / "history.jsonl"
    rows = []
    if p.exists():
        for line in p.read_text(errors="replace").splitlines():
            try:
                rows.append(json.loads(line))
            except ValueError:
                pass
    return rows


def analyze(report: dict, history: list[dict]) -> None:
    now = dt.datetime.fromisoformat(report["ts"])
    s = report["series"]
    older = [r for r in history if (now - dt.datetime.fromisoformat(r["ts"])).days >= 6]
    wk = older[-1] if older else None
    week = {k: round(v - wk["series"][k], 2) for k, v in s.items() if wk and k in wk["series"]}
    since_fix: dict[str, dict] = {}
    regressed = []
    for key, label, fixed, tol in SERIES:
        if not fixed or tol is None:
            continue
        base, base_date = s[key], report["date"]
        for r in history:
            if r["date"] >= fixed and key in r.get("series", {}):
                base, base_date = r["series"][key], r["date"]
                break
        since_fix[key] = {"baseline": base, "baseline_date": base_date, "delta": round(s[key] - base, 2), "tol": tol}
        if s[key] - base > tol:
            regressed.append({"key": key, "label": label, "gb": s[key], "baseline": base, "tol": tol})
    prev = history[-1] if history else {}
    over5 = {f["name"] for f in report["detail"]["drive"]["folders"] if not f["pinned"] and f["local_gb"] > 5}
    prev_over5 = {f["name"] for f in prev.get("detail", {}).get("drive", {}).get("folders", [])
                  if not f.get("pinned") and f.get("local_gb", 0) > 5}
    ch = report["detail"]["chrome"]
    report["deltas"] = {"week": week, "week_ref": wk["ts"] if wk else None, "since_fix": since_fix}
    report["flags"] = {
        "regressed": regressed,
        "free_drop_week_gb": round(-week["free"], 2) if "free" in week else None,
        "chrome_framework_versions": ch["framework_versions"],
        "chrome_pending_relaunch_gb": ch["pending_relaunch_gb"],
        "drive_unpinned_over_5gb": sorted(over5),
        "drive_unpinned_over_5gb_twice": sorted(over5 & prev_over5),
        "reports": len(history) + 1,
    }


def fmt(v: float | None) -> str:
    return "" if v is None else f"{v:+.2f}"


def markdown(r: dict) -> str:
    s, d = r["series"], r["detail"]
    week, since = r["deltas"]["week"], r["deltas"]["since_fix"]
    reg = {x["key"] for x in r["flags"]["regressed"]}
    ref = r["deltas"]["week_ref"]
    lines = [
        f"# Disk report {r['date']}",
        "",
        f"Free: {s['free']:.1f} GB of {d['size']:.0f} GB. The week column compares with the report of "
        + (ref[:10] if ref else "(no report 6 or more days old)") + ".",
        "",
        "| Bucket | GB | Week | Since fix | Tol | |",
        "| --- | ---: | ---: | ---: | ---: | --- |",
    ]
    for key, label, _fixed, tol in SERIES:
        sf = since.get(key)
        lines.append(f"| {label} | {s[key]:.2f} | {fmt(week.get(key))} | {fmt(sf['delta']) if sf else ''} | "
                     f"{tol if tol is not None else ''} | {'REGRESSED' if key in reg else ''} |")
    lines += ["", "## Drive (local GB / logical GB, files)", ""]
    for f in d["drive"]["folders"][:12]:
        lines.append(f"- {f['name']}: {f['local_gb']:.2f} / {f['logical_gb']:.2f} GB, {f['files']} files"
                     + (" (pinned)" if f["pinned"] else ""))
    lines += ["", "## Render frames", ""]
    lines += [f"- {x['dir']}: {x['gb']:.2f} GB, newest file {x['newest_age_d']} d old" for x in d["frames"]["dirs"]] or ["- none"]
    lines += ["", "## Simulators", ""]
    lines += [f"- {x['name']} ({x['runtime']}, {x['state']}): {x['gb']:.2f} GB, last boot {x['last_boot_age_d']} d ago"
              for x in d["simulators"]["devices"] if x["gb"] >= 0.05] or ["- no device data over 50 MB"]
    ch = d["chrome"]
    lines += ["", "## Chrome", "",
              f"- framework versions on disk: {ch['framework_versions']} (current {ch['current_version']}), "
              f"old versions {ch['old_versions_gb']:.2f} GB, code-sign clone {ch['code_sign_clone_gb']:.2f} GB: "
              f"a relaunch frees {ch['pending_relaunch_gb']:.2f} GB",
              f"- profile {ch['profile_gb']:.2f} GB (IndexedDB {ch['indexeddb_gb']:.2f}), caches {ch['cache_gb']:.2f}, "
              f"updater {ch['updater_gb']:.2f}"]
    lines += ["", "## Regenerable dirs, top repos", ""]
    lines += [f"- {x['repo']}: {x['gb']:.2f} GB, last commit {x['last_commit']}" for x in d["regenerable"]["top"]] or ["- none"]
    lines += ["", "## Other", "",
              f"- uv: {d['uv']['environments']} script environments, {d['uv']['resident_uv_processes']} resident uv processes",
              f"- staging: {d['staging']['archives']} archives, SSD present {d['staging']['ssd_present']}, "
              f"newest upload {d['staging']['newest_upload_age_h']} h ago",
              f"- Console: {d['console'].get('chats', 0)} chats, {d['console'].get('chats_over_30d', 0)} over 30 d "
              f"({d['console'].get('chats_over_30d_gb', 0):.2f} GB)",
              f"- harness tmp: oldest file {d['tmp']['oldest_age_d']} d, {d['tmp'].get('stale_files', 0)} files over 21 d",
              "- models: " + ", ".join(f"{m['dir']} {m['gb']:.2f}" for m in d["models"]["dirs"]),
              f"- caches: brew {d['caches']['brew_gb']:.2f}, npm {d['caches']['npm_gb']:.2f}, pip {d['caches']['pip_gb']:.2f}, "
              f"~/.cache {d['caches']['dot_cache_gb']:.2f}; simulator runtimes {d['simulators']['runtimes_gb']:.2f}, "
              f"dyld cache {d['simulators']['dyld_cache_gb']:.2f}; Xcode DerivedData {d['regenerable']['xcode_derived_gb']:.2f}; "
              f"Android {d['android']['gb']:.2f}; Homebrew {d['homebrew']['gb']:.2f}",
              ""]
    return "\n".join(lines)


def write_atomic(path: Path, text: str) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text)
    os.replace(tmp, path)


def main() -> int:
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    ap.add_argument("--dry-run", action="store_true", help="print the report, write nothing")
    ap.add_argument("--quiet", action="store_true", help="print only the flags line")
    a = ap.parse_args()
    t0 = time.time()
    history = load_history()
    report = measure()
    analyze(report, history)
    md = markdown(report)
    if a.dry_run:
        print(md)
    else:
        OUT.mkdir(parents=True, exist_ok=True)
        with (OUT / "history.jsonl").open("a") as fh:
            fh.write(json.dumps(report, separators=(",", ":")) + "\n")
        write_atomic(OUT / "latest.json", json.dumps(report, indent=1))
        write_atomic(OUT / "latest.md", md)
        if not a.quiet:
            print(md)
    f = report["flags"]
    reg = ", ".join(x["label"] for x in f["regressed"]) or "none"
    print(f"disk-report: {report['series']['free']:.1f} GB free, regressed: {reg}, "
          f"Chrome relaunch frees {f['chrome_pending_relaunch_gb']:.1f} GB, {time.time() - t0:.0f} s"
          + ("" if a.dry_run else f", written to {OUT}"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
