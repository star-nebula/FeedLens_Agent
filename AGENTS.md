# AGENTS.md — FeedLens Agent 项目指引

项目台账与决策背景在作者本机的知识库中维护，不在本仓库内。

## 项目概述

基于 LangGraph + DeepSeek 的多 Agent 智能信息简报系统。主 Agent 编排 Collection → Ranking → Briefing 三个子 Agent，通过 ReAct 循环自主决策。

## 快速启动

```bash
pip install -r requirements.txt
python scripts/init_db.py          # 初始化 SQLite（11 张表）
streamlit run app.py               # 启动 UI + APScheduler 后台
```

配置 `config/config.yaml`，填写 DeepSeek API Key（支持环境变量 `${DEEPSEEK_API_KEY}`）。

## 一键演示（离线，无需 API Key）

```bash
pip install -r requirements.txt
.\demo.cmd
```

一条命令跑通「采集 → 归一化 → 向量去重 → 排序 → 简报渲染」，产物写到 `demo_out/briefing-<时间戳>.md`；断网 + 空 Key 时 `utils/llm_provider.py` 走 `OfflineProvider`（`build_provider()` 选择），控制台打印 `[llm] offline provider (no api key)`。预期输出逐字见 `README.md` 的 `## Quick Demo（离线，无需 API Key）`。

依赖清单分工：`requirements.txt` 是直接依赖 + 区间（日常安装用），`requirements.lock.txt` 是可复现的 freeze 快照。`typer` 不再钉死版本（旧 freeze 里的 `typer==0.26.7` 与 chromadb / huggingface-hub 冲突，全新环境装不上）。

## 运行测试

**一键验证（推荐先跑这个）**

```bash
python scripts/verify.py            # 依赖预检 + 真实数据流 + 18 组回归套件（约 4~5 分钟）
python scripts/verify.py --fast     # 只跑真实数据流检查（约 20 秒）
python scripts/verify.py -v         # 展开每项检查的完整输出
python scripts/verify.py --only dedup
```

退出码：`0` 全部通过 / `1` 有检查失败（点名 feature + 原始报错）/ `2` inconclusive（缺依赖、环境跑不起来，或 `--only` 一个都没匹配到——**不计为通过**）。

`--only` 的子串同时匹配模块名（`pipeline_dedup_rank`）和 feature 名（`pipeline/dedup-and-rank`），下划线/短横线/斜杠视为等价。

真实数据流检查在 `scripts/verify_checks/`：真的跑 feedparser 解析 fixture、真的用 bge-small-zh 编码、真的写 ChromaDB 和 SQLite，只在 LLM 边界用确定性假 provider。它们不进产品运行路径，所有写入都在临时目录。

**单项回归套件**

```bash
# 全 mock，无需外部依赖
python scripts/test_main_agent.py
python scripts/test_briefing_agent.py
python scripts/test_feedback_agent.py
python scripts/test_memory_manager.py
python scripts/test_integration.py

# 需要 Embedding 模型 + ChromaDB（首次运行会自动下载模型 ~130MB）
python scripts/test_ranking_agent.py
python scripts/test_collection_agent.py

# 需要先启动 MCP search_server
python -m mcp_servers.search_server   # SSE :8100
python scripts/test_mcp_servers.py
```

## 核心架构

- **入口**: `app.py` → Streamlit UI，点"立即运行"触发 `utils/pipeline_runner.py`（子进程）
- **主 Agent**: `agents/main_agent.py` — LangGraph StateGraph，Router(LLM动态路由) + Planner(编排) + Observer(审查)
- **子 Agent**: `agents/collection_agent.py`(RSS采集+搜索补充) → `agents/ranking_agent.py`(向量去重+多因子排序) → `agents/briefing_agent.py`(简报生成+质量检查)
- **共享状态**: `agents/state.py` — `FeedLensState(TypedDict)`，所有 Agent 读写同一 State
- **工具注册**: `tools/tool_registry.py` — 13 个工具 schema，统一 dispatch
- **MCP 服务**: `mcp_servers/search_server.py`(SSE :8100) + `mcp_servers/push_server.py`(stdio)

## 关键配置 (config/config.yaml)

- `agents.max_react_cycles: 3` — ReAct 循环上限
- `agents.collection_mode: pipeline` — 采集模式（pipeline/react）
- `ranking.dedup_threshold: 0.88` — 去重向量阈值
- `enrich_metadata.enabled: false` — LLM 元数据增强默认关闭（省 API）
- `prefilter.enabled: true` — 跨批次向量预过滤
- 支持模型回退链：`llm.fallback` 配置备用 Provider

## LLM Provider

`utils/llm_provider.py` — 统一接口，支持 DeepSeek（主）+ 可扩展备用 Provider。所有 LLM 调用通过 `LLMProvider.chat()` / `chat_with_tools()`。

## Embedding

`utils/embedding.py` — 本地 bge-small-zh-v1.5，首次运行自动下载。`models/vector_store.py` 管理 ChromaDB（3 个集合）。

## 实现约定

改本仓的代码前先读这一节；改动若必须越出本节，同一单内先改本节，并随改动一起提交（约定与代码同进同退）。

### 技术栈与版本

- Python **3.12+**（`numpy>=2.5` / `pandas>=3.1` 不支持 3.11；本机实测 3.13，容器基础镜像 `python:3.12-slim`）。
- 依赖只写在 `requirements.txt`，格式「下限 + 已验证上界」（如 `streamlit>=1.67,<2`），传递依赖交给 pip 解析；`requirements.lock.txt` 是复现快照，**不手工编辑**，只在整环境重新 freeze 时整体替换。
- **新增或放宽任何依赖必须先报批**，并在同一单内更新 `requirements.txt`；改完先跑 `python scripts/verify.py` 再放宽上界。
- 配置一律走 `config/config.yaml` + `${ENV_VAR}` 环境变量，不把 Key、路径、模型名硬编码进代码。

### 目录与命名

- 分层固定：`agents/`（StateGraph 节点）、`tools/`（FC 工具 + 注册）、`models/`（SQLite / ChromaDB）、`utils/`（横切能力）、`mcp_servers/`、`scheduler/`、`ui/pages/`、`scripts/`。
- 模块与函数 `snake_case`，类 `PascalCase`；模块顶部写中文 docstring，公开函数带类型标注（`from typing import List, Dict, Any` 是仓内既有写法，沿用即可）。
- 测试脚本命名 `scripts/test_<对象>.py`；真实数据流检查放 `scripts/verify_checks/`，**不进产品运行路径**，产品代码不得 import 它们。

### 错误处理与日志

- 产品代码（`agents/`、`tools/`、`models/`、`utils/`、`scheduler/`）现有输出惯例是 `print(f"[节点名] ...", flush=True)`，带方括号前缀、必须 `flush=True`（子进程管道里不 flush 会丢行）；新代码沿用这一形态，不要混用未 flush 的 `print`。
- `utils/logging_config.py` 提供 structlog 结构化日志（`get_logger()` / `log_error()`），供需要 JSON 落盘或分级过滤的场景；目前仅 `utils/error_isolation.py` 在用。要用就统一走它，不要另起一套。
- 子 Agent / 可失败节点用 `utils/error_isolation.run_with_isolation` / `isolate_agent_node` 包裹，失败降级并记日志，**不吞异常**：要么记日志后降级，要么向上抛。
- 子进程编码：`scripts/verify.py:175` 给子进程设 `PYTHONIOENCODING=utf-8`，`scripts/test_*.py` 各自 `sys.stdout.reconfigure(encoding="utf-8")`；新增脚本沿用其一，避免 Windows 默认 gbk 让中文日志中途炸掉。

### 测试写法

- 回归脚本是**直接 `python scripts/test_xxx.py` 运行**的断言脚本（`assert` + `[PASS]` 打印），不是 pytest 风格；新增测试沿用同一形态，失败要能让进程以非零码退出。
- 真实数据流检查真跑 feedparser / bge / ChromaDB / SQLite，只在 LLM 边界用确定性假 provider；所有写入落在 `tempfile` 临时目录，**不碰 `data/`、`logs/`**。
- 验证入口只有 `verify.cmd` → `scripts/verify.py`：`0` 通过 / `1` 失败 / `2` inconclusive（**2 不算通过**）。

### 验收前置：工作树必须干净

- **验收官开工前，工作树必须干净**：`git status --porcelain` 输出为空。不为空时验收无效。
- 有未提交改动时，先提交或 `git stash`，并在开工前报总幕僚；不得带着 dirty 树开跑 L2 真机验收。

### 禁用手法

- 不改 `scripts/verify.py` 的检查项、阈值与退出码语义来让结果变绿；不跳过、不注释掉失败的断言或检查。
- 不在代码里写死 POSIX 路径（`/tmp`、`/dev/null` 等），临时文件只用 `tempfile` / `%TEMP%`。
- 不用裸 `except: pass` 吞错；不用 `# type: ignore` / 宽泛 `Any` 掩盖类型问题；不引入未报批的依赖。
- 不把测试/调试逻辑写进产品运行路径（`app.py`、`agents/`、`tools/`、`models/`、`utils/`、`scheduler/`）。

## 注意事项

- SQLite 使用 WAL 模式，数据库文件在 `data/feedlens.db`
- ChromaDB 持久化在 `data/chroma/`，向量预过滤依赖此数据
- `utils/execution_fence.py` — 执行栅栏，防止并发执行
- `utils/error_isolation.py` — 子 Agent 执行隔离，单个失败不阻塞整条管线
- 测试脚本在 `scripts/test_*.py`，不是 pytest 风格，直接 `python scripts/test_xxx.py` 运行

## 当前状态（2026-11-26）

- 本地 HEAD `6e77166`（技术栈去陈旧：12 处 `use_container_width=True` → `width="stretch"`、重写依赖清单、升 certifi/numpy/pandas/streamlit/torch）；父 `1a4987c`（离线一键演示）。**均未推送**，`origin/main` 仍 `7343a73`。
- 验证：`python scripts/verify.py` 24 通过 / 0 失败 / EXIT=0（约 400–660s，视环境）；离线演示 `demo.cmd` EXIT=0。
- 有 Key 但 Key 失效时仍会先尝试联网，报 401/400 后降级到默认简报，`exit 0` —— 属于预期兜底，不是演示失败。
