# zh-mt

Offline Chinese-to-English machine translation. It runs the Argos Translate
zh-en model (an OPUS-MT transformer) on CTranslate2 and does not use the
network or a large language model.

The US-China AI watcher uses it as a second translation, which operates independently, of each
Chinese quote that its Claude analyst translates. The note then shows the two
translations and a check line, so a reader can see a disagreement.

## How to use

```
zh-mt/bin/zh-en "各国应就人工智能治理加强合作。"
echo "中文文本" | zh-mt/bin/zh-en
zh-mt/bin/zh-en --log path/to/mt-log.jsonl "中文文本"
```

`--log` appends `{time, source, translation}` as one JSON line for each call. The
watcher uses this log to make sure that each second translation in the vault
note is the tool's output, unedited.

## Limits

- Use it for full sentences. Single terms are frequently incorrect: 算力
  (compute) gives "I'm counting".
- Agency and person names are frequently incorrect: 国家网信办 (CAC) gives "National
  Office of Letters and Letters". Compare obligations, scope, numbers and
  negation, not names.
- The tool divides sentences on Chinese punctuation (。！？；), not with Stanza.

## Setup

The virtual environment and the model are not in git.

```
cd zh-mt
uv venv .venv
uv pip install --python .venv/bin/python ctranslate2 sentencepiece
M="$HOME/Library/Application Support/exobrain/zh-mt"
mkdir -p "$M"
curl -L -o "$M/zh_en.zip" https://argos-net.com/v1/translate-zh_en-1_9.argosmodel
cd "$M" && unzip zh_en.zip && rm zh_en.zip
```

The full Argos Translate package also installs torch, spaCy and Stanza
(approximately 1 GB). This tool needs only the model files, so it loads them
directly. Set `ZH_MT_MODEL` to use a different model folder.

The model is from the Argos Translate package index (MIT license for the
code; the OPUS-MT model is CC-BY 4.0, from the Helsinki-NLP project).
