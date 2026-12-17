"""linkedin-mcp/attachments.py: names from a LinkedIn page are data, never a path."""

import re
from pathlib import Path

from conftest import REPO, load_script

att = load_script("linkedin-mcp/attachments.py")


def test_safe_name_keeps_an_ordinary_name():
    assert att._safe_name("Sr. IT Technician.docx") == "Sr. IT Technician.docx"  # noqa: SLF001 - unit under test


def test_safe_name_removes_every_path_part():
    for raw in ("../../.zshrc", "/etc/passwd", "..\\..\\x.docx", "a/b/c.pdf"):
        name = att._safe_name(raw)  # noqa: SLF001 - unit under test
        assert "/" not in name and "\\" not in name
        assert not name.startswith(".")
        assert (att.SAVE_ROOT / "t" / name).resolve().parent == (att.SAVE_ROOT / "t").resolve()


def test_safe_name_has_a_fallback():
    assert att._safe_name("..") == "attachment"  # noqa: SLF001 - unit under test
    assert att._safe_name("") == "attachment"  # noqa: SLF001 - unit under test


def test_thread_folder_is_one_plain_segment():
    folder = att._thread_folder("2-AbC1/../==")  # noqa: SLF001 - unit under test
    assert re.fullmatch(r"[A-Za-z0-9_-]+", folder)


def test_wrapper_loads_the_module_and_stays_valid_sh():
    text = (REPO / "bin" / "linkedin-mcp").read_text()
    assert "register_attachment_tools" in text
    # The Python body sits inside single quotes of an sh command.
    body = text.split("-c '", 1)[1].rsplit("' \"$@\"", 1)[0]
    assert "'" not in body
    assert Path(REPO / "linkedin-mcp" / "attachments.py").exists()
