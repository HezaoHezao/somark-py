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
somark login --region global
somark login --api-key sk-...
somark use api
somark use oxr
somark auth status
```

`login` 打开浏览器。`--region` 指定站点：`cn` 为国内站（somark.cn），`global` 为海外站（somark.ai）。不指定时按系统语言选择（中文环境使用国内站，其他使用海外站），提示语言同样跟随系统，输出中会说明如何切换站点。可用 `SOMARK_LANG=zh|en` 强制指定。确认项目后，CLI 把这次会话放进系统凭据库。`login --api-key` 不打开浏览器，导入已有 Key。两种凭据同时存在时，以配置时间较晚的为准。`use` 在 `api`（SoMark API）、`oxr`（OXR Free API）、`private`（私有化部署）之间切换。`auth status` 查看当前服务是否可用。

## 可选解析功能

两个功能默认都关闭，大多数文档不需要打开。

| 参数 | 什么时候打开 | 打开后的变化 |
| --- | --- | --- |
| `--page-rotate` | 扫描件或拍照的页面横着、倒着，或者解析出来文字错乱、顺序不对 | 页面方向矫正：解析前先把页面转正，返回的坐标仍以原页面为准 |
| `--word-tracing` | 需要逐字定位，例如在原文上高亮某个词、点击跳转到原文位置 | 字符级回溯：JSON 的文本块多出 `chars`，JSON 会增大数倍 |

```bash
somark parse scan.pdf --page-rotate
somark parse report.pdf --word-tracing --formats json --out report.json
```

`chars` 的每一项是 `[start, end, x1, y1, x2, y2]`：前两个数是块内 `content` 的半开区间，按 UTF-16 单位计数（文字里没有 emoji 或生僻字时，和 Python 字符串下标一致），后四个数是以 `page_size` 像素为单位的框。没有 `chars` 的块表示没有逐字坐标，请改用块的 `bbox`。`--word-tracing` 总会请求 JSON。在代码里通过 `ExtractConfig` 的 `enable_page_rotate` 和 `enable_word_tracing` 开启。私有化部署需要自身支持这两个功能。

## 文档

官方文档请阅读：[docs.somark.tech/documentation](https://docs.somark.tech/open-source-tools)。

认证、CLI、SDK 示例、异步任务、本地预览、PDF 工具、API 参数和错误处理都在那里。README 只保留入口信息，避免长成另一份更难维护的文档。

## 环境要求

- Python 3.10+
- 远程解析和 `somark usage` 需要应用授权会话，或一把 SoMark API Key。`somark usage` 一次返回整个账户的剩余页数，以及各项目已经用掉的成功页数。日期和 `--project-id` 只筛选用量，不改变剩余页数
- 本地 PDF 工具与 SoMarkDown 预览不需要 API Key

## 许可证

Apache-2.0
