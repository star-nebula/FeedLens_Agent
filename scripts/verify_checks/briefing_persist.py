"""真实数据流检查：简报渲染 + 落库持久化。

用真实 SQLite（临时文件）走 update_memory_node 的落库路径：
raw_items / deduped_items / briefs / briefing_items 四张表必须真的写进去，
并且 briefing_items 的 rank 顺序要和 ranked_items 一致。
LLM 与记忆摘要在这里打桩——检查的是持久化契约，不是模型输出。
"""

import json
from unittest import mock

from models.database import Database


NAME = "briefing/render-and-persist"
DESCRIPTION = "真实 SQLite 落库：3 条排序条目 → briefs 1 行 + briefing_items 3 行且 rank 顺序与排序一致"


def _ranked_items():
    """三条已排序条目，分数递减，标题带可校验的中文内容。"""
    return [
        {
            "id": "item-a",
            "title": "大模型推理成本下降八成",
            "summary": "多家厂商下调推理价格，长上下文场景成本显著降低。",
            "url": "https://example.com/a",
            "source": "示例如源",
            "category": "科技",
            "published_at": "2026-11-13T08:00:00",
            "importance": 4,
            "_score": 0.91,
        },
        {
            "id": "item-b",
            "title": "开源 Agent 框架发布 2.0",
            "summary": "新版补齐多智能体编排与可观测性。",
            "url": "https://example.com/b",
            "source": "开源周报",
            "category": "科技",
            "published_at": "2026-11-12T09:30:00",
            "importance": 3,
            "_score": 0.74,
        },
        {
            "id": "item-c",
            "title": "向量数据库基准测试结果公布",
            "summary": "在千万级召回场景下的延迟与召回率对比。",
            "url": "https://example.com/c",
            "source": "基准实验室",
            "category": "科技",
            "published_at": "2026-11-11T20:00:00",
            "importance": 3,
            "_score": 0.62,
        },
    ]


def _briefing(ranked):
    """按 generate_briefing_node 的顺序组装简报：LLM 产出 → 回填 → 渲染。"""
    from agents.briefing_agent import _render_markdown, _build_item_index, _backfill_briefing_items

    briefing = {
        "title": "AI 基础设施周报",
        "summary": "本周关注推理成本、Agent 框架与向量检索三件事。",
        "items": [
            {
                "id": item["id"],
                "title": item["title"],
                "summary": item["summary"],
                "source": item["source"],
                "url": item["url"],
                "published_at": item["published_at"],
                "importance": item["importance"],
            }
            for item in ranked
        ],
        "generated_at": "2026-11-14T09:00:00",
    }
    _backfill_briefing_items(briefing, _build_item_index(ranked))
    briefing["_markdown"] = _render_markdown(briefing)
    return briefing


def run(ctx):
    import agents.main_agent as main_agent

    db_path = str(ctx["db_path"])
    db = Database(db_path)
    db.init_schema()
    with db.get_connection() as conn:
        conn.execute("INSERT INTO users (goal_text) VALUES (?)", ("关注 AI 基础设施",))

    ranked = _ranked_items()
    briefing = _briefing(ranked)
    markdown = briefing["_markdown"]

    # 渲染契约：标题、每条粗体标题、评分与来源元数据行都要出现
    assert markdown.startswith("# AI 基础设施周报"), f"Markdown 标题行异常: {markdown.splitlines()[0]!r}"
    for item in ranked:
        assert f"**{item['title']}**" in markdown, f"渲染丢失条目《{item['title']}》"
        assert item["url"] in markdown, f"渲染丢失链接 {item['url']}"
    assert "评分: 0.910" in markdown, "渲染未输出评分（final_score 未回填到渲染字段）"
    assert "###" not in markdown, "渲染出现 ### 分割标题（回归到旧的分类格式）"
    ctx["log"](f"渲染 {len(markdown)} 字符，{len(ranked)} 条全部含标题/链接/评分")

    state = {
        "user_id": 1,
        "session_id": "verify-session",
        "trigger_type": "manual",
        "goal_text": "关注 AI 基础设施",
        "collected_items": ranked,
        "ranked_items": ranked,
        "briefing": briefing,
        "brief_quality": 0.82,
        "coordinator_observation": {"completeness": 0.82, "issues": []},
        "planner_reason": "verify: 标准三板斧",
        "react_cycle_count": 0,
        "push_status": "sent",
    }

    with mock.patch.object(main_agent, "add_memory", return_value={"log_id": 1, "chroma_doc_id": "verify"}), \
         mock.patch.object(main_agent, "EmbeddingModel", return_value=ctx["embedding"]):
        result = main_agent.update_memory_node(state)

    assert result.get("status") == "completed", f"update_memory_node 未返回 completed: {result}"

    with db.get_connection() as conn:
        rows = conn.execute(
            """SELECT bi.rank, bi.final_score, ri.title
                 FROM briefing_items bi
                 JOIN deduped_items di ON di.id = bi.item_id
                 JOIN raw_items ri ON ri.id = di.representative_item_id
                WHERE bi.briefing_id = (SELECT MAX(id) FROM briefs)
                ORDER BY bi.rank"""
        ).fetchall()
        brief_count = conn.execute("SELECT COUNT(*) AS n FROM briefs").fetchone()["n"]
        run_logs = conn.execute("SELECT COUNT(*) AS n FROM run_logs").fetchone()["n"]
        stored = conn.execute("SELECT content_md, quality_score FROM briefs ORDER BY id DESC LIMIT 1").fetchone()

    assert brief_count == 1, f"briefs 表应写入 1 行，实际 {brief_count} 行"
    assert run_logs == 1, f"run_logs 应写入 1 行，实际 {run_logs} 行"
    assert stored["content_md"] == markdown, "briefs.content_md 与渲染结果不一致"
    assert abs(stored["quality_score"] - 0.82) < 1e-6, f"briefs.quality_score 应为 0.82，实际 {stored['quality_score']}"
    assert len(rows) == 3, f"briefing_items 应写入 3 行，实际 {len(rows)} 行"
    assert [row["rank"] for row in rows] == [1, 2, 3], f"rank 顺序异常: {[row['rank'] for row in rows]}"
    assert [row["title"] for row in rows] == [item["title"] for item in ranked], (
        "入库条目顺序与 ranked_items 不一致"
    )
    assert [round(row["final_score"], 3) for row in rows] == [0.91, 0.74, 0.62], (
        f"final_score 落库异常: {[row['final_score'] for row in rows]}"
    )
    ctx["log"](f"落库: briefs={brief_count}, briefing_items={len(rows)}, run_logs={run_logs}，rank 1-3 与排序一致")
