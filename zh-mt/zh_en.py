"""Offline Chinese-to-English translation for a second, independent opinion.

The US-China AI watcher's analyst is a large language model that translates
the Chinese quotes it keeps. This tool gives a translation from a different
kind of system (an OPUS-MT transformer packaged by Argos Translate, run on
CTranslate2), with no network and no language model, so the two can be
compared and a disagreement marked for review.

Argos Translate itself pulls in torch, spaCy and Stanza (about 1 GB). Its
model package only needs CTranslate2 and SentencePiece, so this loads the
package directly and splits sentences on Chinese punctuation instead of Stanza.

INVARIANTS:
  - Output is the model's text, unedited.
  - With --log, every call appends one JSON line {time, source, translation},
    so a caller can prove that a quoted "second translation" came from here.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import re
import sys
from datetime import datetime
from pathlib import Path

import ctranslate2
import sentencepiece as spm

MODEL_DIR = Path(
    os.environ.get(
        "ZH_MT_MODEL",
        Path.home() / "Library/Application Support/exobrain/zh-mt/translate-zh_en-1_9",
    )
)


def split_sentences(text: str) -> list[str]:
    parts = re.split(r"(?<=[。！？；!?;])", text.strip())
    return [p.strip() for p in parts if p.strip()]


def translate(text: str) -> str:
    ctranslate2.set_log_level(logging.ERROR)
    sp = spm.SentencePieceProcessor(model_file=str(MODEL_DIR / "sentencepiece.model"))
    translator = ctranslate2.Translator(str(MODEL_DIR / "model"), device="cpu", compute_type="int8")
    sentences = split_sentences(text)
    tokens = [sp.encode(s, out_type=str) for s in sentences]
    results = translator.translate_batch(tokens, beam_size=4, max_decoding_length=512)
    # The target side is SentencePiece pieces; "\u2581" marks a word start.
    out = ["".join(r.hypotheses[0]).replace("\u2581", " ").strip() for r in results]
    return " ".join(out)


def main() -> int:
    parser = argparse.ArgumentParser(description="Offline zh->en translation (Argos/OPUS-MT model)")
    parser.add_argument("text", nargs="?", help="Chinese text; read from stdin if omitted")
    parser.add_argument("--log", help="append {time, source, translation} as JSON lines to this file")
    args = parser.parse_args()

    text = args.text if args.text is not None else sys.stdin.read()
    if not text.strip():
        print("zh-en: no input text", file=sys.stderr)
        return 2
    if not (MODEL_DIR / "model").is_dir():
        print(f"zh-en: model missing at {MODEL_DIR}, see zh-mt/README.md", file=sys.stderr)
        return 1

    result = translate(text)
    print(result)
    if args.log:
        entry = {"time": datetime.now().astimezone().isoformat(), "source": text.strip(), "translation": result}
        with open(args.log, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
