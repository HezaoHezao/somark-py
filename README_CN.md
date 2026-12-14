# somark-py

[![Python](https://img.shields.io/badge/python-3.10%2B-blue.svg)](https://www.python.org/)
[![License: Apache 2.0](https://img.shields.io/badge/License-Apache%202.0-blue.svg)](LICENSE)
[![PyPI version](https://img.shields.io/pypi/v/somark.svg)](https://pypi.org/project/somark/)

[SoMark](https://somark.ai) 官方 Python SDK 与 CLI 工具。

这个仓库是 SoMark SDK + CLI 统一规范的 Python 实现。JavaScript/TypeScript 实现在 [`somark-js`](https://github.com/SoMarkAI/somark-js)。同一个产品目标，两种语言生态。

## 安装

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

`login` 打开浏览器。不带 `--region` 时按本机语言选站（中文环境走国内站，其他走国外站），提示语言同样跟随本机，输出里会告诉你怎么切换站点。可用 `SOMARK_LANG=zh|en` 强制指定。确认项目后，CLI 把这次会话放进系统凭据库。`login --api-key` 不打开浏览器，导入已有 Key。两样都在时，后配置的优先。`use` 在 `auto`（官网 API）、`oxr`、`private` 之间切换。`auth status` 查看当前档是否可用。

## 文档

官方文档请阅读：[docs.somark.tech/documentation](https://docs.somark.tech/open-source-tools)。

认证、CLI、SDK 示例、异步任务、本地预览、PDF 工具、API 参数和错误处理都在那里。README 只保留入口信息，避免长成另一份更难维护的文档。

## 环境要求

- Python 3.10+
- 远程解析和 `somark usage` 需要应用授权会话，或一把 SoMark API Key。`somark usage` 一次返回整个账户的剩余页数，以及各项目已经用掉的成功页数。日期和 `--project-id` 只筛选用量，不改变剩余页数
- 本地 PDF 工具与 SoMarkDown 预览不需要 API Key

## 许可证

Apache-2.0
