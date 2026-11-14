#!/usr/bin/env python
"""FeedLens 统一验证入口。

一条命令跑完全部检查：

    python scripts/verify.py                # 全部：依赖预检 + 真实数据流 + 回归套件
    python scripts/verify.py --fast         # 跳过回归套件，只跑真实数据流（约 40s）
    python scripts/verify.py --only dedup   # 只跑名字含该子串的真实数据流检查
    python scripts/verify.py -v             # 展开每项检查的完整输出

`--only` 的子串同时匹配检查的模块名（pipeline_dedup_rank）和传入点名的
feature（pipeline/dedup-and-rank）：下划线、短横线、斜杠视为等价。
一个都没匹配到会以退出码 2 结束并列出可用检查名，绝不静默判为通过。

退出码约定（供 CI / 交接审阅使用）：

    0    全部检查通过
    1    有检查失败（输出中点名失败的 feature 并附原始错误要点）
    2    inconclusive：依赖缺失 / 环境跑不起来，未得到可信结论
         （绝不把跑不起来当成通过）

设计约束：
  - 本脚本与 scripts/verify_checks/ 不进产品运行路径，产品代码不 import 它们。
  - 所有检查在临时目录里跑，不写仓库 data/、logs/、mock_chroma/。
  - 子进程一律以 utf-8 输出，避免 Windows 默认 gbk 让中文日志中途炸掉。
"""

from __future__ import annotations

import argparse
import importlib
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import traceback
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = PROJECT_ROOT / "scripts"
CHECKS_DIR = SCRIPTS_DIR / "verify_checks"
FIXTURES_DIR = SCRIPTS_DIR / "test_data"
SUITE_TIMEOUT = 300

# Windows 控制台默认 gbk：产品代码里的 ✓ / ⏱ 之类符号会让 print 直接抛
# UnicodeEncodeError，检查还没断言就先炸了。整个入口统一切到 utf-8。
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

PASS, FAIL, INCONCLUSIVE = "PASS", "FAIL", "INCONCLUSIVE"

# ---------------------------------------------------------------- 依赖预检
# (模块名, pip 包名, 检查里用到它的 feature 说明)
REQUIRED_MODULES = [
    ("feedparser", "feedparser", "RSS 采集"),
    ("yaml", "PyYAML", "配置加载"),
    ("dotenv", "python-dotenv", "环境变量"),
    ("numpy", "numpy", "向量计算"),
    ("torch", "torch", "embedding 推理后端"),
    ("sentence_transformers", "sentence-transformers", "bge 向量模型"),
    ("chromadb", "chromadb", "向量库"),
    ("langgraph", "langgraph", "Agent 编排"),
    ("openai", "openai", "LLM provider 客户端"),
    ("structlog", "structlog", "结构化日志"),
    ("apscheduler", "APScheduler", "定时调度"),
]

EMBEDDING_MODEL = "BAAI/bge-small-zh-v1.5"

# 真实数据流检查：(模块名, 期望的一条断言要点)
DATAFLOW_CHECKS = [
    ("pipeline_dedup_rank", "采集→归一化→向量去重→排序"),
    ("dedup_llm_arbitration", "去重中间区间 LLM 仲裁（假 provider）"),
    ("briefing_generate_node", "简报生成节点：LLM 输出→回填→渲染"),
    ("briefing_persist", "简报渲染→SQLite 落库"),
]

# 回归套件：按 feature 归组，全部是仓库里已有、且自检通过退出码的脚本
REGRESSION_SUITES = [
    ("agent/main-graph", "主 Agent 图与节点契约", ["test_main_agent"]),
    ("agent/routing", "Router 路由决策", ["test_router"]),
    ("agent/integration", "StateGraph 全链路（全 mock）", ["test_integration"]),
    ("agent/main-finishing", "主 Agent 收敛与收尾", ["test_main_agent_finishing"]),
    ("collection/pipeline", "采集流水线与搜索补充", ["test_collection_pipeline"]),
    ("collection/agent", "采集 Agent 字段契约", ["test_collection_agent"]),
    ("ranking/agent", "去重节点与多因子排序", ["test_ranking_agent"]),
    ("ranking/expand-threshold", "expand 阈值传递（pytest 风格）", ["test_expand_threshold"]),
    ("briefing/agent", "简报 Agent 契约", ["test_briefing_agent"]),
    ("briefing/react", "简报 ReAct 重试与收敛", ["test_briefing_agent_react"]),
    ("briefing/render", "简报 Markdown 渲染", ["test_briefing_render"]),
    ("feedback/agent", "反馈与偏好更新", ["test_feedback_agent"]),
    ("memory/manager", "两层记忆读写", ["test_memory_manager"]),
    ("memory/cold-start", "冷启动→偏好切换", ["test_cold_start_switch"]),
    ("scheduler/push", "定时调度与破例推送", ["test_push_scheduler"]),
    ("mcp/compat", "MCP 服务端兼容层", ["test_mcp_compat"]),
    ("tools/fc-tools", "FC 工具集读写", ["test_fc_tools"]),
    ("infra/logging", "日志与监控", ["test_logging_monitoring"]),
]


class Report:
    """收集每项的结论，最后统一汇总与给出退出码。"""

    def __init__(self, verbose: bool):
        self.verbose = verbose
        self.rows: list[tuple[str, str, str, str, float]] = []
        self.started = time.perf_counter()

    def add(self, feature: str, status: str, detail: str, output: str = "", elapsed: float = 0.0):
        self.rows.append((feature, status, detail, output, elapsed))
        mark = {PASS: "PASS", FAIL: "FAIL", INCONCLUSIVE: "INCONCLUSIVE"}[status]
        line = f"[{mark:<12}] {feature:<28} {detail}"
        print(line, flush=True)
        if self.verbose and output:
            for chunk in output.rstrip().splitlines():
                print(f"    | {chunk}", flush=True)

    def failures(self):
        return [row for row in self.rows if row[1] == FAIL]

    def inconclusive(self):
        return [row for row in self.rows if row[1] == INCONCLUSIVE]

    def summary(self) -> int:
        elapsed = time.perf_counter() - self.started
        passed = sum(1 for row in self.rows if row[1] == PASS)
        failed = self.failures()
        unknown = self.inconclusive()

        if not self.rows:
            # 一条检查都没跑：这不是通过，是没得到结论
            print("\n" + "=" * 78, flush=True)
            print("结果: 0 通过, 0 失败, 0 inconclusive", flush=True)
            print("=" * 78, flush=True)
            print("\n[verify] 没有任何检查被执行，不能判为通过。", flush=True)
            print("\nVERIFY INCONCLUSIVE", flush=True)
            return 2

        print("\n" + "=" * 78, flush=True)
        print(f"结果: {passed} 通过, {len(failed)} 失败, {len(unknown)} inconclusive "
              f"| 耗时 {elapsed:.1f}s", flush=True)
        print("=" * 78, flush=True)

        if failed:
            print("\n失败项（需要修的就是这些 feature）:", flush=True)
            for feature, _, detail, output, _ in failed:
                print(f"  - {feature}: {detail}", flush=True)
                tail = [line for line in output.rstrip().splitlines() if line.strip()][-12:]
                for line in tail:
                    print(f"      {line}", flush=True)
        if unknown:
            print("\n未能得出结论（不计为通过）:", flush=True)
            for feature, _, detail, _, _ in unknown:
                print(f"  - {feature}: {detail}", flush=True)

        if failed:
            print("\nVERIFY FAILED", flush=True)
            return 1
        if unknown:
            print("\nVERIFY INCONCLUSIVE", flush=True)
            return 2
        print("\nVERIFY OK", flush=True)
        return 0


def _run(cmd: list[str], cwd: Path, timeout: int = SUITE_TIMEOUT) -> tuple[int, str]:
    """以 utf-8 跑子进程，返回 (退出码, 合并输出)。"""
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    env.pop("HF_HUB_OFFLINE", None)  # 允许首次自动下载模型；已有缓存时不会联网
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(cwd),
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired as exc:
        output = (exc.output or b"").decode("utf-8", "replace")
        return 124, output + f"\n[verify] 超时（>{timeout}s）"
    return proc.returncode, proc.stdout.decode("utf-8", "replace")


def preflight(report: Report) -> bool:
    """依赖预检。任何缺项都直接判 inconclusive，不进入检查阶段。"""
    print("── 依赖预检 " + "─" * 62, flush=True)
    missing = []
    for module, package, feature in REQUIRED_MODULES:
        try:
            importlib.import_module(module)
        except Exception as exc:  # ImportError 以外也接住：装坏了同样是环境问题
            missing.append((module, package, feature, f"{type(exc).__name__}: {exc}"))

    if missing:
        for module, package, feature, err in missing:
            report.add(
                f"deps/{module}",
                INCONCLUSIVE,
                f"缺依赖，{feature} 无法验证（pip install {package}）",
                err,
            )
        print(
            f"\n[verify] 依赖不全，跳过全部检查。先安装：\n"
            f"    {sys.executable} -m pip install -r requirements.txt\n",
            flush=True,
        )
        return False

    report.add("deps/installed", PASS, f"{len(REQUIRED_MODULES)} 个关键依赖可导入（{sys.executable}）")

    # 模型权重：本地缓存缺失时明确报告，而不是让检查脚本超时或静默降级
    try:
        from huggingface_hub import constants as hf_constants

        cache = Path(hf_constants.HF_HUB_CACHE) / f"models--{EMBEDDING_MODEL.replace('/', '--')}"
        if not cache.exists():
            report.add(
                "deps/embedding-model",
                INCONCLUSIVE,
                f"本地无 {EMBEDDING_MODEL} 权重，向量相关检查无法可信进行",
                f"缓存目录: {cache}",
            )
            return False
        size_mb = sum(f.stat().st_size for f in cache.rglob("*") if f.is_file()) / 1024 / 1024
        if size_mb < 10:
            report.add("deps/embedding-model", INCONCLUSIVE, f"权重文件不完整（{size_mb:.1f} MB）", str(cache))
            return False
        report.add("deps/embedding-model", PASS, f"{EMBEDDING_MODEL} 本地权重 {size_mb:.1f} MB")
    except Exception as exc:
        report.add("deps/embedding-model", INCONCLUSIVE, "无法确认 embedding 模型可用", repr(exc))
        return False

    return True


def _norm_selector(text: str) -> str:
    """把选择子串与被匹配名都归一到同一形态：下划线/短横线/斜杠/空格一律当分隔符。"""
    return re.sub(r"[\s_\-/]+", "-", text.strip().lower()).strip("-")


def select_dataflow(only: str | None) -> list[tuple[str, str]]:
    """按 --only 子串筛选真实数据流检查。空子串表示全选，不做任何匹配。"""
    if not only or not only.strip():
        return list(DATAFLOW_CHECKS)
    needle = _norm_selector(only)
    return [
        check for check in DATAFLOW_CHECKS
        if needle in _norm_selector(check[0]) or needle in _norm_selector(check[1])
    ]


def _available_checks(names: list[tuple[str, str]]) -> str:
    """列出可用检查名，方便 --only 写错时立刻看到该填什么。"""
    lines = []
    for module_name, description in names:
        try:
            module = importlib.import_module(f"verify_checks.{module_name}")
            alias = getattr(module, "NAME", "")
        except Exception:
            alias = ""
        suffix = f"  （别名 {alias}）" if alias else ""
        lines.append(f"    - {module_name}{suffix}\n        {description}")
    return "\n".join(lines)


def run_dataflow(report: Report, selected: list[tuple[str, str]], workspace: Path) -> None:
    """真实数据流检查：每条都在自己的临时目录里跑，互不污染。"""
    print("\n── 真实数据流检查 " + "─" * 58, flush=True)
    sys.path.insert(0, str(PROJECT_ROOT))

    from utils.embedding import EmbeddingModel  # 共用一次模型加载，避免每项重复 5s 冷启动

    embedding = EmbeddingModel()

    for module_name, description in selected:
        started = time.perf_counter()
        case_dir = workspace / module_name
        # 产品代码里数据库/向量库路径是相对的（data/feedlens.db、data/chroma），
        # 所以检查目录里必须真有 data/，且运行时 cwd 就是这个检查目录。
        case_dir.mkdir(parents=True, exist_ok=True)
        (case_dir / "data").mkdir(exist_ok=True)
        feature_name = f"dataflow/{module_name}"  # 通过与失败都报模块名，机器汇总才对得上
        try:
            module = importlib.import_module(f"verify_checks.{module_name}")
            ctx = {
                "fixtures": FIXTURES_DIR,
                "case_dir": case_dir,
                "chroma_dir": case_dir / "data" / "chroma",
                "db_path": case_dir / "data" / "feedlens.db",
                "notifications": case_dir / "data" / "notifications.jsonl",
                "embedding": embedding,
                "log": lambda msg: print(f"    · {msg}", flush=True),
            }
            previous = os.getcwd()
            os.chdir(case_dir)  # 产品代码里有若干相对路径（data/chroma 等），隔离到临时目录
            try:
                module.run(ctx)
            finally:
                os.chdir(previous)
            report.add(feature_name, PASS, description, elapsed=time.perf_counter() - started)
        except AssertionError as exc:
            report.add(
                feature_name,
                FAIL,
                f"断言失败: {exc}",
                traceback.format_exc(),
                time.perf_counter() - started,
            )
        except Exception:
            report.add(
                feature_name,
                FAIL,
                "检查过程中抛异常",
                traceback.format_exc(),
                time.perf_counter() - started,
            )



def run_regressions(report: Report, workspace: Path) -> None:
    """已有 scripts/test_*.py 回归套件，在隔离 cwd 下逐个跑。"""
    print("\n── 回归套件 " + "─" * 66, flush=True)
    sandbox = workspace / "regression"
    sandbox.mkdir(parents=True, exist_ok=True)
    (sandbox / "data").mkdir(exist_ok=True)
    # test_integration 会读通知队列文件，先放一个空文件避免它因缺文件失败
    (sandbox / "data" / "notifications.jsonl").touch()

    for feature, description, script_stems in REGRESSION_SUITES:
        for stem in script_stems:
            script = SCRIPTS_DIR / f"{stem}.py"
            if not script.exists():
                report.add(f"regression/{feature}", FAIL, f"回归脚本缺失: scripts/{stem}.py")
                continue
            started = time.perf_counter()
            if stem == "test_expand_threshold":
                cmd = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", str(script)]
            else:
                cmd = [sys.executable, str(script)]
            code, output = _run(cmd, cwd=sandbox)
            elapsed = time.perf_counter() - started
            if code == 0:
                report.add(f"regression/{feature}", PASS, description, elapsed=elapsed)
            else:
                report.add(
                    f"regression/{feature}",
                    FAIL,
                    f"{description}（退出码 {code}）",
                    output,
                    elapsed,
                )


def main() -> int:
    parser = argparse.ArgumentParser(description="FeedLens 一键验证")
    parser.add_argument("--fast", action="store_true", help="只跑依赖预检 + 真实数据流检查")
    parser.add_argument("--only", default=None, help="只跑名字包含该子串的真实数据流检查（匹配不到即 exit 2）")
    parser.add_argument("-v", "--verbose", action="store_true", help="展开每项检查的完整输出")
    args = parser.parse_args()

    print("=" * 78, flush=True)
    print(f"FeedLens verify | {PROJECT_ROOT} | python {sys.version.split()[0]}", flush=True)
    print(f"Python: {sys.executable}", flush=True)
    print("=" * 78, flush=True)

    report = Report(verbose=args.verbose)
    if not preflight(report):
        return report.summary()

    selected = select_dataflow(args.only)
    if not selected:
        # P0：零匹配不是"没东西可跑所以通过"，是没得到任何结论。必须 exit 2。
        print("\n── 检查选择 " + "─" * 66, flush=True)
        print(f"[verify] --only {args.only!r} 没有匹配到任何真实数据流检查。", flush=True)
        print("[verify] 可用的检查名：", flush=True)
        print(_available_checks(DATAFLOW_CHECKS), flush=True)
        print("\nVERIFY INCONCLUSIVE", flush=True)
        return 2

    workspace = Path(tempfile.mkdtemp(prefix="feedlens-verify-"))
    try:
        run_dataflow(report, selected, workspace)
        # --only 会进一步收窄检查范围，此时再叠加 -v 之外的参数没有意义：
        # 明确指定了子集就只跑子集，避免"选了 1 项却跑了 18 组回归"的误解。
        if not args.fast and not args.only:
            run_regressions(report, workspace)
    finally:
        shutil.rmtree(workspace, ignore_errors=True)

    return report.summary()


if __name__ == "__main__":
    sys.exit(main())
