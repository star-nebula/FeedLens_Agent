"""真实数据流检查：采集 → 归一化 → 向量去重 → 排序。

这条检查不使用产品 mock：feedparser 真的解析本地 fixture，
bge-small-zh-v1.5 真的编码（离线本地权重），ChromaDB 真的写入临时目录。
排序直接调用产品的 rank_items_node，不在这里重写打分公式——
否则产品排序坏掉时检查会自己算对，等于让检查闭嘴。
唯一的替身是 LLM 边界（去重中间区间裁决），因为检查不能依赖外部 API。

排序段做两层断言：
  1. 每个分项（similarity / recency / importance）与检查方独立算出的期望值一致，
     权重公式改错、时间衰减常数改错、importance 归一化改错都会红；
  2. 总分等于「分项 × ranking_detail 里报告的权重」的加权和，
     加权项配错（比如把 importance 权重套到 recency 上）也会红。
预筛段显式放一条 >72h 的旧闻，断言它真的被丢掉、且计数正确。
"""

import math
from datetime import datetime, timedelta
from unittest import mock

from tools.fc_tools import fetch_rss, normalize_items, deduplicate
from utils.embedding import EmbeddingModel
from models.vector_store import VectorStore


NAME = "pipeline/dedup-and-rank"
DESCRIPTION = (
    "真实 feedparser + bge 向量 + Chroma 去重，再走产品 rank_items_node："
    "4 条含 1 组重复 → 保留 3 条，1 条旧闻被 72h 预筛丢弃，分项与权重逐项核对"
)

# 冷启动权重（config.yaml weights_cold）。反馈数为 0 时必须用这一组。
EXPECTED_COLD_WEIGHTS = {
    "similarity": 0.40,
    "recency": 0.25,
    "preference": 0.10,
    "importance": 0.25,
}

# 每条唯一条目在排序前的安排：距今小时数 + 原始重要性（>1 会走归一化分支）
RANKING_PLAN = {
    "AI 大模型取得突破性进展": (1, 4.2),     # 最新 + 最重要，必须排首位
    "Python 3.14 正式发布": (7, 0.6),       # 重要性 <= 1，直接用
    "开源社区热议 Agent 框架选型": (13, 0.5),
}


def _cosine(vec_a, vec_b) -> float:
    """检查方独立实现的余弦相似度（与产品公式同义，但独立写一遍）。"""
    dot = sum(a * b for a, b in zip(vec_a, vec_b))
    mag_a = math.sqrt(sum(a * a for a in vec_a))
    mag_b = math.sqrt(sum(b * b for b in vec_b))
    if mag_a <= 0 or mag_b <= 0:
        return 0.0
    return max(0.0, dot / (mag_a * mag_b))


def _expected_importance(raw_importance: float) -> float:
    """importance 归一化契约：>1 时映射到 (raw-1)/4，否则原值。"""
    return (raw_importance - 1.0) / 4.0 if raw_importance > 1.0 else raw_importance


def run(ctx):
    feed_path = ctx["fixtures"] / "sample_feed.xml"
    ctx["log"](f"RSS fixture: {feed_path.name}")

    raw = fetch_rss([str(feed_path)], max_workers=1, timeout=5)
    errors = [item for item in raw if "error" in item]
    assert not errors, f"feedparser 解析 fixture 失败: {errors[0].get('error')}"
    assert len(raw) == 3, f"fixture 应解析出 3 条，实际 {len(raw)} 条"
    ctx["log"](f"feedparser 解析出 {len(raw)} 条: {[i['title'] for i in raw]}")

    items = normalize_items(raw)
    assert all(item["id"] and len(item["id"]) == 32 for item in items), "normalize_items 未生成 32 位条目 ID"
    assert len({item["id"] for item in items}) == 3, "归一化后条目 ID 不唯一"

    # 追加一条与首条同事件的改写报道，制造真实重复
    duplicate = {
        "title": "AI大模型取得突破性进展！研究人员宣布训练效率大幅提升",
        "summary": "研究人员表示，大型语言模型的训练效率获得重大突破。",
        "url": "https://mirror.example.com/ai-breakthrough",
        "published_at": datetime.now().isoformat() + "Z",
        "source": "mirror",
    }
    items = items + normalize_items([duplicate])
    assert len(items) == 4, f"构造后应 4 条，实际 {len(items)} 条"

    embedding_model = EmbeddingModel()
    vector_store = VectorStore(persist_dir=str(ctx["chroma_dir"]), embedding_fn=embedding_model.encode)
    vector_store.init_collections()

    unique_items, duplicate_pairs = deduplicate(
        items,
        vector_store=vector_store,
        embedding_model=embedding_model,
        llm_provider=None,  # 中间区间不接受 LLM 裁决，只检验高阈值向量判重
        threshold_high=0.88,
        threshold_low=0.70,
    )

    assert len(unique_items) == 3, (
        f"去重后应保留 3 条，实际 {len(unique_items)} 条；判重对: {duplicate_pairs}"
    )
    assert len(duplicate_pairs) == 1, f"应记录 1 条重复关系，实际 {len(duplicate_pairs)} 条: {duplicate_pairs}"

    pair = duplicate_pairs[0]
    assert pair["dedup_method"] == "vector_threshold", (
        f"重复关系应由向量阈值判定，实际方法: {pair['dedup_method']}"
    )
    assert pair["similarity_score"] >= 0.88, (
        f"判重相似度应 >= 0.88，实际 {pair['similarity_score']:.4f}"
    )
    duplicate_id = items[3]["id"]
    kept_ids = {item["id"] for item in unique_items}
    assert duplicate_id not in kept_ids, "重复条目未被移除"
    assert pair["item_b_id"] == duplicate_id, (
        f"重复关系应点名后出现的重复条目 {duplicate_id[:8]}，实际 {pair['item_b_id'][:8]}"
    )
    ctx["log"](
        f"判重: {pair['item_a_id'][:8]}… ↔ {pair['item_b_id'][:8]}… "
        f"相似度 {pair['similarity_score']:.3f} ({pair['dedup_method']})"
    )

    goal_embedding = embedding_model.encode(["AI 大模型 训练效率"]).tolist()[0]

    # --- 排序输入：3 条唯一条目按计划设定新鲜度与重要性 ---
    # fixture 里的 pubDate 是固定的 6 月，距离现在远超 72h，必须重映射才能进入排序；
    # 但预筛本身不放松：下面那条 100 小时前的旧闻用的是原始时间，不打任何补丁。
    # 关键：故意让输入顺序与期望分数顺序相反（最该垫底的排第一），
    # 否则「没排序」的输出恰好等于输入顺序，断言会假绿。
    now = datetime.now()
    planned = []
    for item in unique_items:
        hours_ago, raw_importance = RANKING_PLAN.get(item["title"], (5, 0.5))
        shifted = dict(item)
        shifted["published_at"] = (now - timedelta(hours=hours_ago)).isoformat()
        shifted["importance"] = raw_importance
        planned.append(shifted)
    ranked_input = sorted(planned, key=lambda i: i["published_at"])  # 最旧的排第一 = 最该垫底的排第一

    stale_raw = {
        "title": "三个月前的一条旧闻（预筛应丢弃）",
        "summary": "这条新闻的发布时间早于 72 小时窗口，用于验证预筛真的会丢。",
        "url": "https://example.com/stale",
        "published_at": (now - timedelta(hours=100)).isoformat(),
        "source": "stale",
    }
    stale_item = normalize_items([stale_raw])[0]
    stale_item["importance"] = 0.9
    stale_id = stale_item["id"]
    ranked_input.append(stale_item)
    assert len(ranked_input) == 4, f"排序输入应 4 条（3 新 + 1 旧），实际 {len(ranked_input)} 条"

    # 排序走产品节点，不在这里复刻打分公式
    import agents.ranking_agent as ranking_agent

    with mock.patch.object(ranking_agent, "_load_preference_vectors", return_value=(None, None)):
        result = ranking_agent.rank_items_node({
            "collected_items": ranked_input,
            "goal_embedding": goal_embedding,
            "feedback_history": [],
            "user_id": 1,
            "max_briefing_items": 10,
        })

    ranked = result.get("ranked_items", [])
    detail = result.get("ranking_detail", {})
    scores = [round(item["_score"], 4) for item in ranked]

    # --- 输入顺序与期望顺序相反，否则「没排序」也能通过顺序断言 ---
    input_order = [item["title"] for item in ranked_input]
    assert input_order[0] != "AI 大模型取得突破性进展", (
        f"检查构造有误：输入首条已是期望首位，排序断言会假绿（输入顺序 {input_order}）"
    )

    # --- 预筛：旧闻必须真的被丢掉，且计数正确 ---
    assert len(ranked) == 3, f"排序后应输出 3 条（旧闻已丢弃），实际 {len(ranked)} 条"
    assert stale_id not in {item["id"] for item in ranked}, (
        "超过 72h 的旧闻没有被预筛丢弃，排序结果里仍出现它"
    )
    assert detail.get("prescreened_dropped") == 1, (
        f"ranking_detail.prescreened_dropped 应为 1，实际 {detail.get('prescreened_dropped')}"
    )
    assert detail.get("total_items") == 3, (
        f"预筛后进入排序的条目应为 3，实际 {detail.get('total_items')}"
    )
    ctx["log"](f"预筛: 4 -> {detail.get('total_items')} 条（丢弃 {detail.get('prescreened_dropped')} 条旧闻）")

    # --- 顺序与构成 ---
    assert scores == sorted(scores, reverse=True), f"rank_items_node 输出未按分数降序: {scores}"

    top = ranked[0]
    assert top["title"].startswith("AI"), (
        f"与目标最相关且最新的条目应排首位，实际首位是《{top['title']}》"
    )
    assert top["_score"] > ranked[-1]["_score"], (
        f"排序未生效：首位 {top['_score']:.4f} 未高于末位 {ranked[-1]['_score']:.4f}"
    )

    weights = detail.get("weights", {})
    assert detail.get("weight_mode") == "cold_start", (
        f"无反馈时应为冷启动权重，实际模式 {detail.get('weight_mode')}"
    )
    for key, expected in EXPECTED_COLD_WEIGHTS.items():
        assert abs(float(weights.get(key, -1)) - expected) < 1e-9, (
            f"冷启动权重 {key} 应为 {expected}，实际 {weights.get(key)}（权重配置被改了）"
        )

    # 逐项核对：每个分项都要等于检查方独立算出的期望值
    for item in ranked:
        title = item["title"]
        hours_ago, raw_importance = RANKING_PLAN[title]
        item_detail = item.get("_score_detail", {})
        assert set(item_detail) == {"similarity", "recency", "preference", "importance"}, (
            f"《{title}》_score_detail 字段不完整: {item_detail}"
        )

        expected_similarity = _cosine(item.get("embedding") or [], goal_embedding)
        assert abs(item_detail["similarity"] - expected_similarity) < 2e-3, (
            f"《{title}》similarity 分项异常：期望 {expected_similarity:.4f}，"
            f"实际 {item_detail['similarity']:.4f}（相似度公式被改了）"
        )

        expected_recency = math.exp(-hours_ago / 24.0)
        assert abs(item_detail["recency"] - expected_recency) < 2e-3, (
            f"《{title}》recency 分项异常：{hours_ago}h 前发布期望 {expected_recency:.4f}，"
            f"实际 {item_detail['recency']:.4f}（时间衰减公式被改了）"
        )

        expected_importance = _expected_importance(raw_importance)
        assert abs(item_detail["importance"] - expected_importance) < 2e-3, (
            f"《{title}》importance 分项异常：原始 {raw_importance} 期望 {expected_importance:.4f}，"
            f"实际 {item_detail['importance']:.4f}（importance 归一化被改了）"
        )

        # 冷启动且无反馈：preference 由 similarity 代理
        assert abs(item_detail["preference"] - item_detail["similarity"]) < 2e-3, (
            f"《{title}》冷启动 preference 应由 similarity 代理，"
            f"实际 preference={item_detail['preference']} similarity={item_detail['similarity']}"
        )

        # 总分 = 分项 × 报告权重 的加权和（分项已四舍五入，留 2e-3 余量）
        expected_total = (
            weights["similarity"] * item_detail["similarity"]
            + weights["recency"] * item_detail["recency"]
            + weights["preference"] * item_detail["preference"]
            + weights["importance"] * item_detail["importance"]
        )
        assert abs(item["_score"] - expected_total) < 2e-3, (
            f"《{title}》总分与加权公式不符：期望 {expected_total:.4f}，实际 {item['_score']:.4f}"
            f"（分项 {item_detail}，权重 {weights}）"
        )

    assert detail.get("ranked_items") == 3, f"ranking_detail.ranked_items 异常: {detail}"

    # --- 第二组：warm 权重（4 个权重互不相同），把"配错权重项"逼出来 ---
    # 冷启动下 recency 与 importance 都是 0.25，两者互换在数学上等价，抓不到；
    # warm 权重是 0.30/0.20/0.40/0.10，任何错配都会让加权和偏掉。
    warm_feedback = [{"item_id": "", "feedback_type": "like"} for _ in range(3)]
    with mock.patch.object(ranking_agent, "_load_preference_vectors", return_value=(None, None)):
        warm_result = ranking_agent.rank_items_node({
            "collected_items": [dict(item) for item in ranked_input],
            "goal_embedding": goal_embedding,
            "feedback_history": warm_feedback,
            "user_id": 1,
            "max_briefing_items": 10,
        })
    warm_detail = warm_result.get("ranking_detail", {})
    warm_weights = warm_detail.get("weights", {})
    assert warm_detail.get("weight_mode") == "with_feedback", (
        f"3 条反馈时应切到 warm 权重，实际模式 {warm_detail.get('weight_mode')}"
    )
    assert len({round(float(v), 4) for v in warm_weights.values()}) == 4, (
        f"warm 权重应有 4 个互不相同的值，实际 {warm_weights}"
    )
    for item in warm_result.get("ranked_items", []):
        wd = item["_score_detail"]
        expected_warm_total = (
            warm_weights["similarity"] * wd["similarity"]
            + warm_weights["recency"] * wd["recency"]
            + warm_weights["preference"] * wd["preference"]
            + warm_weights["importance"] * wd["importance"]
        )
        assert abs(item["_score"] - expected_warm_total) < 2e-3, (
            f"《{item['title']}》warm 总分与加权公式不符：期望 {expected_warm_total:.4f}，"
            f"实际 {item['_score']:.4f}（分项 {wd}，权重 {warm_weights}）——某项权重被配错"
        )
    ctx["log"](
        "warm 权重核对: " + " ".join(f"{k}={warm_weights[k]}" for k in warm_weights)
    )

    # --- 第三组：预筛窗口配置真的生效（48h 边界） ---
    # 单独一次调用，只把 ranking.prescreen_hours 改成 48（不碰仓内 config.yaml）：
    # 30h 前的条目必须保留，60h 前的必须丢弃。
    # 如果 _load_ranking_config 又漏掉这个键（回到永远 72h），60h 那条会被保留，
    # 下面的断言立刻变红——这条检查就是锁住"配置能生效"这个契约的。
    window_hours = 48
    boundary_items = []
    for label, hours_ago in (("30h", 30), ("60h", 60)):
        entry = normalize_items([{
            "title": f"预筛边界条目 {label}",
            "summary": f"这条新闻发布于 {hours_ago} 小时前，用于验证 {window_hours}h 预筛窗口。",
            "url": f"https://example.com/prescreen-{hours_ago}",
            "published_at": (now - timedelta(hours=hours_ago)).isoformat(),
            "source": "prescreen",
        }])[0]
        entry["importance"] = 0.5
        boundary_items.append(entry)
    keep_id, drop_id = boundary_items[0]["id"], boundary_items[1]["id"]

    real_ranking_config = ranking_agent._load_ranking_config

    def _patched_load_config():
        """只改底层配置字典，让产品自己的 _load_ranking_config 去读这个键。

        不能 phatch _load_ranking_config 的返回值——那样等于自己把 prescreen_hours
        塞进去，配置漏接线时检查照样绿，正是要防的那种假绿。
        """
        cfg = dict(real_ranking_config_snapshot)
        ranking_cfg = dict(cfg.get("ranking", {}))
        ranking_cfg["prescreen_hours"] = window_hours
        cfg["ranking"] = ranking_cfg
        return cfg

    # 先用产品真实代码拿一份当前配置的深拷贝，再把 ranking.prescreen_hours 改掉
    import copy

    from utils.config import load_config as _real_load_config

    real_ranking_config_snapshot = copy.deepcopy(_real_load_config())

    with mock.patch.object(ranking_agent, "_load_preference_vectors", return_value=(None, None)):
        with mock.patch.object(ranking_agent, "load_config", side_effect=_patched_load_config):
            boundary_result = ranking_agent.rank_items_node({
                "collected_items": [dict(item) for item in boundary_items],
                "goal_embedding": goal_embedding,
                "feedback_history": [],
                "user_id": 1,
                "max_briefing_items": 10,
            })

    kept_ids = {item["id"] for item in boundary_result.get("ranked_items", [])}
    boundary_detail = boundary_result.get("ranking_detail", {})
    assert keep_id in kept_ids, (
        f"预筛 {window_hours}h 时，{30}h 前的条目应被保留，实际被丢弃"
        f"（ranking_detail={boundary_detail}）——预筛窗口没有按配置生效"
    )
    assert drop_id not in kept_ids, (
        f"预筛 {window_hours}h 时，{60}h 前的条目必须被丢弃，实际被保留"
        f"——预筛窗口没有按配置生效（很可能 prescreen_hours 未被 _load_ranking_config 读出）"
    )
    assert boundary_detail.get("prescreened_dropped") == 1, (
        f"预筛 {window_hours}h 应恰好丢弃 1 条，实际 {boundary_detail.get('prescreened_dropped')}"
    )
    assert boundary_detail.get("total_items") == 1, (
        f"预筛 {window_hours}h 后应剩 1 条进入排序，实际 {boundary_detail.get('total_items')}"
    )
    ctx["log"](f"预筛窗口配置: prescreen_hours={window_hours} → 30h 前保留、60h 前丢弃")
    ctx["log"](
        "分项核对: " + " | ".join(
            f"{item['title'][:12]}… sim={item['_score_detail']['similarity']:.3f} "
            f"rec={item['_score_detail']['recency']:.3f} "
            f"imp={item['_score_detail']['importance']:.3f}"
            for item in ranked
        )
    )
    ctx["log"](
        f"rank_items_node 排序: 首位《{top['title']}》{top['_score']:.3f} → 末位 "
        f"{ranked[-1]['_score']:.3f}，权重模式 {detail.get('weight_mode')}"
    )
