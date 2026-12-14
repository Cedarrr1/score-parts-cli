# AI 谱务助手 / Score Parts Assistant

A Windows-first desktop workflow for orchestra librarians: import partwise MusicXML scores, generate individual A4 PDF parts, review local quality findings, and prepare a delivery bundle. The conversion engine also remains available as a command-line tool.

**Supported input:** `.mxl`, `.musicxml`, `.xml` partwise MusicXML. MIDI transcription and PDF score recognition are outside this release.

输入须为 partwise 格式的 MusicXML。MXL 优先读取 `META-INF/container.xml` 指定的总谱；每个 `score-part` 生成一份分谱。原总谱的分页与换行会在分谱中重新排版，音符、休止符、力度和奏法等记谱内容保留在所选声部中。排练或出版前请人工核对分谱，尤其是翻页位置。安装与命令说明见下文。

## 多轮交互排版与评测

桌面端的交互排版支持跨轮更新目标、引用历史版本和确认候选。研究代码与原有批处理 CLI 共用谱面生成与验收能力。

| 模块 | 代码与实验 |
| --- | --- |
| 路由与执行 | [路由](src/score_parts/layout_router.py)限定当前可选动作，[控制器](src/score_parts/task_controller.py)校验状态、来源与权限。参见 [G7f](docs/G7f.md) 和 [G14](docs/G14-HARNESS.md)。 |
| 任务记忆 | [任务记忆](src/score_parts/task_memory.py)维护当前目标与版本关系。参见 [G13](docs/G13-MEMORY.md) 和 [Memory 与 ToolSandbox 对照](docs/G20-MEMORY-TOOLSANDBOX.md)。 |
| 求解与验收 | [多目标排版](src/score_parts/multi_layout.py)与[独立验收](src/score_parts/verifier.py)配合使用。参见 [G8–G9](docs/G8-G9.md)。 |

安装下方桌面依赖后，可在仓库根目录运行本地测试。可选服务与编排器依赖见 [pyproject.toml](pyproject.toml)。

```powershell
$env:QT_QPA_PLATFORM = "offscreen"
.\.venv\Scripts\python.exe -X utf8 -m unittest discover -s tests -v
```

[benchmarks](benchmarks/) 收录基础评测样本。[tools](tools/) 包含数据构建、实验和审计脚本。实验报告中的 `output/` 和 `tmp/` 路径指向本地运行产物。部分研究实验还需要外部语料、独立环境或模型服务，常规测试不复跑在线实验。

## Install and start

Python 3.10 or newer is required. For a source checkout:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[desktop]"
.\.venv\Scripts\score-parts-desktop.exe
```

The desktop app supports file and folder drop, part selection, an A4 engraving scale, filename templates (`{title}`, `{part}`, `{id}`), saved presets, page preview, review findings, and confirmed delivery packaging. Each run creates a new `batch-...` directory, so older results are not silently overwritten.

The batch directory contains one folder per score, individual part PDFs, `manifest.json`, and `report.html`. After a human confirms review, the app creates `delivery.zip`. Unresolved findings remain visible in the report and bundle.

## Command-line tools

The original command is unchanged:

```powershell
score-parts "quartet.mxl" -o parts
score-parts "quartet.mxl" --list-parts
score-parts "quartet.mxl" --part "Violin I" --scale 70 --overwrite
```

The new batch command accepts multiple files or directories and writes a report:

```powershell
score-parts-batch "scores" "extra-score.mxl" -o "deliveries" --filename-pattern "{title} - {part}"
```

Errors are recorded per score; one bad file does not stop the remaining batch. The original score files are not copied into the delivery folder.

## Quality checks and review limits

Local checks confirm selected part and measure counts, exact preservation of each source measure's content during extraction, PDF readability and page count, A4 size, visible blank pages, title and part label, edge ink, sparse last pages, and potentially awkward page turns. These checks do **not** establish that the original score is musically correct or that every page turn is playable. Final review is required.

An optional online AI review considers **only a page the user selects and explicitly approves**. The client sends a rendered PNG plus title, part name, and page number; it does not send the MXL file or full PDF. Suggestions are marked as AI findings and cannot edit the score. The trial server stores quota counts but no page images. The model provider processes uploaded pages under its own terms; operators must disclose the provider and retention policy before issuing trial access.

To use online review, enter the HTTPS trial service URL and an issued token in the desktop app. The app does not save the token. Offline generation and quality checks work without an account, token, or network access.

## Trial service (operator setup)

The service is optional and is intended to be deployed behind HTTPS. Install `.[service]` and set these environment variables on the **server only**:

| Variable | Purpose |
| --- | --- |
| `OPENAI_API_KEY` | Model provider credential; never put it in the desktop app. |
| `OPENAI_MODEL` | A vision-capable Responses API model chosen by the operator. |
| `SCORE_PARTS_TRIAL_TOKENS` | Comma-separated invite tokens. Use long, random values. |
| `SCORE_PARTS_TRIAL_LIMIT` | Maximum pages per token; default 30. |
| `SCORE_PARTS_USAGE_DB` | Persistent SQLite quota database path. |

Start with `uvicorn score_parts.ai_service:app --host 127.0.0.1 --port 8000` for local testing. In public deployment, place it behind HTTPS, protect environment secrets, persist the quota database, disable request-body logging, and provision unique tokens for invited users. No public service URL or trial tokens are included in this repository.

## Windows package

Run `powershell -ExecutionPolicy Bypass -File .\build_windows.ps1` on Windows. It builds a portable `dist/ScorePartsAssistant-Windows.zip` and runs a packaged self-test. A fresh Windows machine still needs a separate installation and sample-score check before a public beta. The ZIP is a portable distribution, not a signed installer.

## Development

```powershell
python -m pip install -e ".[desktop,service,build]"
python -m unittest discover -s tests -v
```

See [release checks](RELEASE_CHECKLIST.md) for the remaining trial launch gates and third-party license notes. Source scores and generated parts are intentionally excluded from the repository.

## Agent research CLI

The independent verifier, bounded agent controller, three project skills and synthetic pilot are documented in [AGENTIC.md](docs/AGENTIC.md). Install `.[agent]` for real model calls; offline workflow/rule runs require no credentials. Agent receipts distinguish covered hard checks from human review, and musical page-turn safety remains unchecked.
