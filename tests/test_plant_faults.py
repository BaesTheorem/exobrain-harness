"""bin/plant-faults: a count of caught faults is evidence only when each run
reads the code that is on disk, and when the tool refuses to count without a
passing control.

On 2026-12-14 a fault that changed one digit left its bytecode in the scratch
copy (same size, same mtime second as the clean file), and two later faults
read as caught by a test that the stale bytecode failed. The second control
caught it. Each case here runs the real tool on a planted project in a temp
folder.
"""

import re
import shutil
import subprocess
import sys
from pathlib import Path

TOOL = Path(__file__).resolve().parent.parent / "bin" / "plant-faults"
MOD = "def week_open(week):\n    return week - 1\n\n\ndef twice(x):\n    return x * 2\n"
TEST = ("import sys\nfrom pathlib import Path\n\nsys.path.insert(0, str(Path(__file__).resolve().parent.parent))\n"
        "from pkg import mod\n\n\ndef test_week_open():\n    assert mod.week_open(15) == {want}\n")


def run(tmp_path: Path, faults: list[tuple], want: int = 14) -> tuple[int, str, Path | None]:
    """(exit code, output, the kept scratch folder) of one run on a planted project."""
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "__init__.py").write_text("")
    (tmp_path / "pkg" / "mod.py").write_text(MOD)
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_mod.py").write_text(TEST.format(want=want))
    (tmp_path / "spec.py").write_text(f"TESTS = ['tests/test_mod.py']\nCOPY = ['pkg', 'tests']\nFAULTS = {faults!r}\n")
    r = subprocess.run([sys.executable, str(TOOL), "spec.py", "--root", str(tmp_path), "--keep"], cwd=tmp_path,
                       capture_output=True, text=True, timeout=180, check=False)
    kept = re.search(r"scratch folder kept: (.+)", r.stdout)
    return r.returncode, r.stdout + r.stderr, Path(kept.group(1).strip()) if kept else None


def test_a_same_length_fault_leaves_no_bytecode_behind(tmp_path):
    faults = [("the window opens a week early", "pkg/mod.py", "    return week - 1\n", "    return week - 2\n"),
              ("the window opens a week late", "pkg/mod.py", "    return week - 1\n", "    return week - 0\n")]
    code, out, scratch = run(tmp_path, faults)
    try:
        assert code == 0, out
        assert "control (clean copy, 3 files): PASS" in out and "control again: PASS" in out
        assert "2 of 2 planted faults caught" in out and "MISSED" not in out
        assert scratch is not None and not list(scratch.rglob("*.pyc"))
        assert (scratch / "pkg" / "mod.py").read_text() == MOD        # the copy is clean at the end
    finally:
        if scratch:
            shutil.rmtree(scratch, ignore_errors=True)
    assert (tmp_path / "pkg" / "mod.py").read_text() == MOD            # the source tree was read only


def test_a_fault_that_no_test_reads_is_reported_as_missed(tmp_path):
    faults = [("the window opens a week early", "pkg/mod.py", "    return week - 1\n", "    return week - 2\n"),
              ("twice is thrice", "pkg/mod.py", "    return x * 2\n", "    return x * 3\n")]
    code, out, scratch = run(tmp_path, faults)
    shutil.rmtree(scratch or tmp_path / "none", ignore_errors=True)
    assert code == 1, out
    assert "MISSED twice is thrice" in out and "1 of 2 planted faults caught" in out


def test_no_count_without_a_passing_control(tmp_path):
    faults = [("the window opens a week early", "pkg/mod.py", "    return week - 1\n", "    return week - 2\n")]
    code, out, scratch = run(tmp_path, faults, want=99)                # the clean code fails its test
    shutil.rmtree(scratch or tmp_path / "none", ignore_errors=True)
    assert code == 2, out
    assert "control (clean copy, 3 files): FAIL" in out and "planted faults caught" not in out


def test_a_fault_whose_old_text_is_not_one_line_of_the_file_is_refused(tmp_path):
    faults = [("the text is in the file two times", "pkg/mod.py", "    return ", "    return 1 + "),
              ("the text is not in the file", "pkg/mod.py", "    return week + 1\n", "    return week\n"),
              ("nothing changes", "pkg/mod.py", "    return x * 2\n", "    return x * 2\n")]
    code, out, scratch = run(tmp_path, faults)
    shutil.rmtree(scratch or tmp_path / "none", ignore_errors=True)
    assert code == 2, out
    for name in ("the text is in the file two times", "the text is not in the file", "nothing changes"):
        assert name in out
    assert "control" not in out
