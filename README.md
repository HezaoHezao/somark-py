# somark-py

[![Python](https://img.shields.io/badge/python-3.10%2B-blue.svg)](https://www.python.org/)
[![License: Apache 2.0](https://img.shields.io/badge/License-Apache%202.0-blue.svg)](LICENSE)
[![PyPI version](https://img.shields.io/pypi/v/somark.svg)](https://pypi.org/project/somark/)

The official Python SDK and CLI for [SoMark](https://somark.ai).

This repository is the Python implementation of the shared SoMark SDK + CLI contract. The JavaScript/TypeScript implementation lives in [`somark-js`](https://github.com/SoMarkAI/somark-js). Same product, different runtime.

## Install

```bash
pip install somark
```

## CLI

```bash
somark login
somark login --region cn
somark login --region global
somark login --api-key sk-...
somark use api
somark use oxr
somark auth status
```

`login` opens the browser. Without `--region`, the site follows this machine's language (Chinese: China site; otherwise global site), prompts are shown in the same language, and the output tells you how to switch sites. `SOMARK_LANG=zh|en` overrides the detection. After you confirm a project, the CLI stores that session in the system credential store. `login --api-key` imports an existing key without the browser. When both are present, the one configured later is used. `use` switches `api` (official API), `oxr`, or `private`. `auth status` reports whether the active tier is ready.

## Optional parsing features

Both are off by default. Most documents need neither.

| Option | Turn it on when | What changes |
| --- | --- | --- |
| `--page-rotate` | Scanned or photographed pages are sideways or upside down, or the parsed text comes out garbled or in the wrong order | Pages are turned upright before parsing. Coordinates still refer to the original page |
| `--word-tracing` | You need the position of individual characters, for example to highlight a word in the original or jump to it | Text blocks in the JSON output get `chars`. The JSON becomes several times larger |

```bash
somark parse scan.pdf --page-rotate
somark parse report.pdf --word-tracing --formats json --out report.json
```

Each item in `chars` is `[start, end, x1, y1, x2, y2]`: a half-open range in the block's `content`, counted in UTF-16 units (the same as Python string indexes unless the text has emoji or rare characters), and the box in `page_size` pixels. A block without `chars` has no character positions; use its `bbox` instead. `--word-tracing` always requests JSON. In code, set `enable_page_rotate` and `enable_word_tracing` in `ExtractConfig`. A private deployment has to support these features itself.

## Documentation

Read the official documentation at [docs.somark.tech/documentation](https://docs.somark.tech/open-source-tools).

The docs cover authentication, CLI usage, SDK examples, async tasks, local preview, PDF utilities, API parameters, and error handling. This README stays intentionally short so it does not become a second, worse documentation site.

## Requirements

- Python 3.10+
- Remote parsing and `somark usage` need an application session or a SoMark API key. `somark usage` reports remaining pages for the whole account, plus successful pages used by each project. Dates and `--project-id` filter only the usage, not the remaining pages
- No API key required for local PDF utilities or SoMarkDown preview
- Docker/Ubuntu PDF rendering may require system libraries: `apt-get install -y --no-install-recommends libxcb1 libgl1 libglib2.0-0`

## License

Apache-2.0
