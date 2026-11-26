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
