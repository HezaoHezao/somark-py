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
somark login --region ai
somark login --api-key sk-...
somark use auto
somark use oxr
somark auth status
```

`login` opens the browser. Without `--region`, the site follows this machine's language (Chinese: China site; otherwise global site), prompts are shown in the same language, and the output tells you how to switch sites. `SOMARK_LANG=zh|en` overrides the detection. After you confirm a project, the CLI stores that session in the system credential store. `login --api-key` imports an existing key without the browser. When both are present, the one configured later is used. `use` switches `auto` (official API), `oxr`, or `private`. `auth status` reports whether the active tier is ready.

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
