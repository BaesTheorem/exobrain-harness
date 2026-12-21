#!/usr/bin/env python3
"""
Extract PNG page images from Supernote .note files using supernotelib.

Usage:
    python3 supernote-parser.py <note_file> <output_dir>
    python3 supernote-parser.py /path/to/file.note /tmp/pages

Outputs one PNG per page: page_0.png, page_1.png, etc.
Prints JSON summary to stdout for Claude to parse.

INVARIANTS (do not break these in an edit):
  - stdout is machine-parsed JSON only. Diagnostics go to stderr; a stray
    print() breaks the watcher that consumes this.
  - UnsupportedFileFormat after a Supernote firmware update means the file
    signature bumped: upgrade supernotelib, the .note file is not corrupt.
  - pageHashes are only comparable within one supernotelib version; renderer
    upgrades change hashes for identical ink, so a hash mismatch alone must
    not trigger reprocessing after an upgrade.
  - A cloud-only Drive file that DriveFS cannot download fails with errno 11
    (EDEADLK). The parser then reads the bytes through bin/drive-fetch (Drive
    API, md5-checked). That call is a subprocess because top-level dirs do not
    import each other. drive-fetch output goes to stderr, never stdout.
"""

import errno
import hashlib
import io
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

import supernotelib


def sha256_file(path: str) -> str:
    """Compute SHA-256 hash of a file."""
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(8192), b""):
            h.update(chunk)
    return h.hexdigest()


DRIVE_FETCH = Path(__file__).resolve().parent.parent / "bin" / "drive-fetch"


def read_note_bytes(note_path: str) -> bytes:
    """Read a .note file. If DriveFS cannot hydrate it (EDEADLK), get it from the Drive API."""
    try:
        return Path(note_path).read_bytes()
    except OSError as exc:
        if exc.errno != errno.EDEADLK:
            raise
    print(f"DriveFS read failed (EDEADLK); fetching {note_path} through drive-fetch", file=sys.stderr)
    with tempfile.TemporaryDirectory() as tmp:
        local = Path(tmp) / Path(note_path).name
        subprocess.run(
            [sys.executable, str(DRIVE_FETCH), note_path, "-o", str(local)],
            check=True, timeout=300, stdout=sys.stderr,
        )
        return local.read_bytes()


def extract_pages(note_path: str, output_dir: str) -> dict:
    os.makedirs(output_dir, exist_ok=True)

    notebook = supernotelib.load(io.BytesIO(read_note_bytes(note_path)))

    total_pages = notebook.get_total_pages()
    converter = supernotelib.converter.ImageConverter(notebook)

    pages = []
    page_hashes = {}
    for i in range(total_pages):
        out_path = os.path.join(output_dir, f"page_{i}.png")
        img = converter.convert(i)
        img.save(out_path)
        pages.append(out_path)
        page_hashes[str(i)] = sha256_file(out_path)

    return {
        "source": note_path,
        "total_pages": total_pages,
        "output_dir": output_dir,
        "pages": pages,
        "page_hashes": page_hashes,
    }


if __name__ == "__main__":
    if len(sys.argv) != 3:
        print(f"Usage: {sys.argv[0]} <note_file> <output_dir>", file=sys.stderr)
        sys.exit(1)

    result = extract_pages(sys.argv[1], sys.argv[2])
    print(json.dumps(result, indent=2))
