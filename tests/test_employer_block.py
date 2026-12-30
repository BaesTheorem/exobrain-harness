"""The employer blocklist matches the employer, never a product name in a title."""
from conftest import load_script

B = load_script("job-search/employer_block.py")

RULES = {"acme": {"why": "test", "hosts": ["careers.acme.example"]}}


def test_blocks_employer_and_its_divisions():
    for name in ("Acme", "Acme Health", "ACME Corporation", "The Acme Company"):
        assert B.blocked(name, rules=RULES) == "acme", name


def test_blocks_apply_host():
    assert B.blocked("", "https://careers.acme.example/job/1", RULES) == "acme"


def test_permits_other_employers():
    assert B.blocked("Acmeworks", rules=RULES) is None
    assert B.blocked("Data for Acme", "https://jobs.other.example/acme-admin", RULES) is None
    assert B.blocked("", "", RULES) is None


def test_missing_file_blocks_nothing(tmp_path, monkeypatch):
    monkeypatch.setattr(B, "BLOCKLIST", tmp_path / "none.json")
    assert B.blocked("Acme") is None
