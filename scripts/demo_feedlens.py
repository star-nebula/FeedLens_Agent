"""FeedLens 离线一键演示（无需 API Key、不联网）。

链路全部复用产品实现，不另写打分/渲染：
  tools.fc_tools.fetch_rss -> tools.fc_tools.normalize_items -> tools.fc_tools.deduplicate
  agents.ranking_agent.rank_items_node
  agents.briefing_agent.generate_briefing_node（内部调用 _render_markdown）

LLM 统一由 utils.llm_provider.build_provider() 选择：无 Key 时自动 OfflineProvider。
"""

import os
import sys
import time
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

os.environ.setdefault("ANONYMIZED_TELEMETRY", "False")
os.environ.setdefault("HF_HUB_DISABLE_PROGRESS_BARS", "1")
os.environ.setdefault("TQDM_DISABLE", "1")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FIXTURE = os.path.join(ROOT, "scripts", "test_data", "sample_feed.xml")
DEMO_OUT = os.path.join(ROOT, "demo_out")
GOAL_TEXT = "AI 大模型 训练效率"


def _fail(message: str) -> int:
    print(f"[demo] FAILED: {message}", flush=True)
    return 1


def main() -> int:
    t_start = time.perf_counter()

    print("[demo] FeedLens 离线一键演示", flush=True)
    print(f"[demo] python={sys.executable}", flush=True)

    os.makedirs(DEMO_OUT, exist_ok=True)
    print(f"[demo] 产物目录: {DEMO_OUT}", flush=True)

    from tools.fc_tools import fetch_rss, normalize_items, deduplicate
    from models.vector_store import VectorStore
    from utils.embedding import EmbeddingModel
    from utils.llm_provider import build_provider
    from utils.config import load_config

    config = load_config()
    ranking_cfg = config.get("ranking", {})
    data_cfg = config.get("data", {})
    persist_dir = config.get("vector_store", {}).get("persist_dir", "data/chroma")
    os.makedirs(os.path.join(ROOT, os.path.dirname(persist_dir) or "."), exist_ok=True)

    # ---------- 1. 采集（本地 fixture，不走 DEFAULT_RSS_SOURCES）----------
    items = fetch_rss([FIXTURE], max_workers=1, timeout=5)
    if not items:
        return _fail(f"采集 0 条，检查 {FIXTURE}")

    # fixture 的 pubDate 是固定历史日期，重映射为最近 1/7/13 小时，
    # 否则会被 rank_items_node 的 72h 预筛全部丢弃。
    now = datetime.now(timezone.utc)
    offsets = [1, 7, 13]
    for idx, item in enumerate(items):
        hours = offsets[idx % len(offsets)]
        item["published_at"] = (now - timedelta(hours=hours)).isoformat().replace("+00:00", "Z")

    # 追加一条改写重复，用于验证「向量去重」真实生效（去重仍是产品实现）
    duplicate = dict(items[0])
    duplicate["title"] = "AI 大模型取得突破性进展！研究人员宣布训练效率大幅提升"
    duplicate["url"] = "http://localhost/test/1-dup"
    items.append(duplicate)
    print(f"[demo] 输入: fixture {len(items) - 1} 条 + 1 条改写重复（共 {len(items)} 条）", flush=True)

    # ---------- 2. 归一化 ----------
    normalized = normalize_items(items)

    # ---------- 3. 向量去重 ----------
    embedding_model = EmbeddingModel()
    vector_store = VectorStore(
        persist_dir=os.path.join(ROOT, persist_dir),
        embedding_fn=embedding_model.encode,
    )
    vector_store.init_collections()
    llm = build_provider(config)
    unique_items, duplicate_pairs = deduplicate(
        normalized,
        vector_store=vector_store,
        embedding_model=embedding_model,
        llm_provider=llm,
        threshold_high=ranking_cfg.get("dedup_threshold", 0.88),
        threshold_low=ranking_cfg.get("dedup_llm_lower", 0.70),
        max_llm_adjudications=ranking_cfg.get("max_llm_adjudications", 20),
    )
    deduped = len(normalized) - len(unique_items)

    # ---------- 4. 排序（产品实现 rank_items_node）----------
    from agents.ranking_agent import rank_items_node

    goal_embedding = embedding_model.encode([GOAL_TEXT]).tolist()[0]
    rank_result = rank_items_node({
        "collected_items": unique_items,
        "goal_embedding": goal_embedding,
        "feedback_history": [],
        "user_id": 1,
        "max_briefing_items": 10,
    })
    ranked_items = rank_result.get("ranked_items", [])
    ranking_detail = rank_result.get("ranking_detail", {})
    if not ranked_items:
        return _fail("排序结果 0 条")

    # ---------- 5. 简报渲染（产品实现 generate_briefing_node）----------
    from agents.briefing_agent import generate_briefing_node

    brief_result = generate_briefing_node({
        "ranked_items": ranked_items,
        "goal_text": GOAL_TEXT,
        "_generate_count": 1,
    })
    briefing = brief_result.get("briefing", {})
    markdown = briefing.get("_markdown", "")
    if not markdown:
        return _fail("简报 markdown 为空")

    # ---------- 6. 落盘 ----------
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    out_path = os.path.join(DEMO_OUT, f"briefing-{stamp}.md")
    with open(out_path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(markdown)
    size_bytes = os.path.getsize(out_path)
    char_count = len(markdown)

    elapsed = time.perf_counter() - t_start
    top = ranked_items[0]

    print("", flush=True)
    print("=" * 60, flush=True)
    print("FeedLens Demo 汇总", flush=True)
    print("=" * 60, flush=True)
    print(f"采集条数          : {len(normalized)}", flush=True)
    print(f"向量去重          : 保留 {len(unique_items)} 条 / 去重掉 {deduped} 条", flush=True)
    print(f"排序条数          : {len(ranked_items)}", flush=True)
    print(f"排序首位标题      : {top.get('title', '')}", flush=True)
    print(f"排序首位分数      : {float(top.get('_score', 0.0)):.4f}", flush=True)
    print(f"简报字符数        : {char_count}", flush=True)
    print(f"产物路径          : {out_path}", flush=True)
    print(f"产物字节数        : {size_bytes}", flush=True)
    print(f"耗时              : {elapsed:.1f}s", flush=True)
    print("=" * 60, flush=True)

    if size_bytes <= 200 or char_count <= 200:
        return _fail(f"产物过小: {size_bytes} bytes / {char_count} chars")

    print("DEMO READY streamlit run app.py", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
