"""Collection Agent tests aligned with the current pipeline API."""

import os
import sys
import unittest.mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.stdout.reconfigure(encoding="utf-8")
sys.stderr.reconfigure(encoding="utf-8")

import agents.collection_agent as ca
from tools.fc_tools import enrich_metadata, fetch_rss, normalize_items


def make_state(**kwargs):
    return {
        "session_id": "test-session",
        "user_id": 1,
        "trigger_type": "daily_briefing",
        "goal_text": "关注 AI Agent 技术进展",
        "structured_goal": {
            "topics": ["AI Agent", "大模型", "多智能体"],
            "keywords": ["AI", "Agent", "LLM"],
            "preferred_sources": [],
        },
        **kwargs,
    }


def test_build_agent_pipeline_mode():
    print("\n[test] build_collection_agent - pipeline 模式")
    with unittest.mock.patch.object(
        ca, "load_config", return_value={"agents": {"collection_mode": "pipeline"}}
    ):
        agent = ca.build_collection_agent()
    assert hasattr(agent, "invoke")
    assert agent._fn == ca.run_collection_pipeline
    print("  [PASS] pipeline wrapper 正确")


def test_build_agent_react_mode():
    print("\n[test] build_collection_agent - react 兼容模式")
    with unittest.mock.patch.object(
        ca, "load_config", return_value={"agents": {"collection_mode": "react"}}
    ):
        agent = ca.build_collection_agent()
    assert hasattr(agent, "invoke")
    assert agent._fn == ca.run_collection_agent
    print("  [PASS] react wrapper 兼容")


def test_get_rss_sources_and_query():
    print("\n[test] RSS 源与搜索词构造")
    with unittest.mock.patch("models.database.Database") as mock_db:
        mock_db.return_value.get_connection.return_value.__enter__.return_value.execute.return_value.fetchall.return_value = []
        preferred = ca._get_rss_sources(
            make_state(structured_goal={"preferred_sources": ["http://example.com/feed"]})
        )
        defaults = ca._get_rss_sources(make_state(structured_goal={"preferred_sources": []}))

    assert preferred == ["http://example.com/feed"]
    assert defaults
    query = ca._get_search_query(make_state())
    assert "AI Agent" in query or "大模型" in query or "多智能体" in query
    print("  [PASS] preferred/default source 与询词回退正确")


def test_pipeline_enough_sources_skips_search():
    print("\n[test] pipeline - RSS 数量与来源数足够")
    items = [
        {"title": f"RSS {i}", "source_url": f"rss_{i % 3}"}
        for i in range(10)
    ]
    normalized = [
        {"id": f"id_{i}", "title": f"标准化 {i}", "source_url": f"rss_{i % 3}"}
        for i in range(10)
    ]

    with unittest.mock.patch.object(ca, "_get_rss_sources", return_value=["rss"]):
        with unittest.mock.patch.object(ca, "_get_search_query", return_value="AI"):
            with unittest.mock.patch.object(
                ca,
                "load_config",
                return_value={
                    "agents": {"collection_search_threshold": 5},
                    "prefilter": {"enabled": False},
                },
            ):
                with unittest.mock.patch.object(ca, "tool_registry") as registry:
                    registry.dispatch.side_effect = [
                        {"items": items},
                        {"items": normalized},
                    ]
                    result = ca.run_collection_pipeline(make_state())

    assert len(result["collected_items"]) == 10
    assert result["search_supplemented"] is False
    assert registry.dispatch.call_count == 2
    print("  [PASS] 未触发 search_web")


def test_pipeline_search_supplement_mocked():
    print("\n[test] pipeline - RSS 不足触发 mock search")
    rss_items = [{"title": "rss", "source_url": "rss_0"}]
    search_items = [{"title": f"search {i}", "source_url": "web_search"} for i in range(4)]
    normalized = [{"id": f"id_{i}", "title": f"normalized {i}"} for i in range(5)]

    with unittest.mock.patch.object(ca, "_get_rss_sources", return_value=["rss"]):
        with unittest.mock.patch.object(ca, "_get_search_query", return_value="AI"):
            with unittest.mock.patch.object(
                ca,
                "load_config",
                return_value={
                    "agents": {"collection_search_threshold": 5},
                    "prefilter": {"enabled": False},
                },
            ):
                with unittest.mock.patch.object(ca, "tool_registry") as registry:
                    registry.dispatch.side_effect = [
                        {"items": rss_items},
                        {"items": search_items},
                        {"items": normalized},
                    ]
                    result = ca.run_collection_pipeline(make_state())

    assert len(result["collected_items"]) == 5
    assert result["search_supplemented"] is True
    assert registry.dispatch.call_count == 3
    print("  [PASS] 搜索补充路径正确且全 mock")


def test_pipeline_all_fail_graceful():
    print("\n[test] pipeline - 全部采集失败")
    with unittest.mock.patch.object(ca, "_get_rss_sources", return_value=["rss"]):
        with unittest.mock.patch.object(ca, "_get_search_query", return_value="AI"):
            with unittest.mock.patch.object(
                ca,
                "load_config",
                return_value={
                    "agents": {"collection_search_threshold": 5},
                    "prefilter": {"enabled": False},
                },
            ):
                with unittest.mock.patch.object(ca, "tool_registry") as registry:
                    registry.dispatch.side_effect = [{"items": []}, {"items": []}]
                    result = ca.run_collection_pipeline(make_state())

    assert result["collected_items"] == []
    assert "共 0 条" in result["collection_summary"]
    assert registry.dispatch.call_count == 2
    print("  [PASS] 空结果优雅降级")


def test_local_fetch_rss_tool():
    print("\n[test] fetch_rss - 本地文件")
    test_feed = os.path.join(os.path.dirname(__file__), "test_data", "sample_feed.xml")
    items = fetch_rss([test_feed], max_workers=1)
    assert len(items) == 3
    assert all("title" in item and "url" in item for item in items)
    print("  [PASS] 本地 RSS 未触网并可解析")


def test_normalize_items_tool():
    print("\n[test] normalize_items")
    items = normalize_items([
        {"title": "  Test Title ", "url": "https://example.com/1", "summary": "summary"},
        {"title": "Title2", "url": "", "content": "content text"},
    ])
    assert all("id" in item and "fetched_at" in item for item in items)
    assert items[0]["title"] == "Test Title"
    print("  [PASS] 字段标准化正确")


def test_enrich_metadata_with_mock_llm():
    print("\n[test] enrich_metadata - mock LLM")
    items = [{"title": "AI 新闻", "summary": "模型进展"}]
    mock_llm = unittest.mock.MagicMock()
    mock_llm.chat.return_value = (
        '[{"category":"科技","keywords":"AI,模型","importance":0.8}]'
    )
    result = enrich_metadata(items, mock_llm)
    assert result[0]["category"] == "科技"
    assert result[0]["importance"] == 0.8
    print("  [PASS] enrich 使用确定性 mock，无外部调用")


def test_pipeline_offline_integration():
    print("\n[test] pipeline - 本地 RSS 离线集成")
    test_feed = os.path.join(os.path.dirname(__file__), "test_data", "sample_feed.xml")
    with unittest.mock.patch.object(ca, "_get_rss_sources", return_value=[test_feed]):
        with unittest.mock.patch.object(ca, "_get_search_query", return_value="AI"):
            with unittest.mock.patch.object(
                ca,
                "load_config",
                return_value={
                    "agents": {"collection_search_threshold": 5},
                    "prefilter": {"enabled": False},
                },
            ):
                with unittest.mock.patch.object(ca, "tool_registry") as registry:
                    def dispatch(name, args):
                        if name == "fetch_rss":
                            return {"items": fetch_rss([test_feed], max_workers=1)}
                        if name == "search_web":
                            return {"items": []}
                        if name == "normalize_items":
                            return {"items": normalize_items(args["items"])}
                        raise AssertionError(f"unexpected tool: {name}")

                    registry.dispatch.side_effect = dispatch
                    agent = ca.build_collection_agent()
                    result = agent.invoke(make_state())

    assert len(result["collected_items"]) == 3
    assert all(
        key in result["collected_items"][0]
        for key in ("id", "title", "url", "category", "keywords", "importance")
    )
    print("  [PASS] 当前 wrapper + pipeline 离线完成")


def main():
    tests = [
        test_build_agent_pipeline_mode,
        test_build_agent_react_mode,
        test_get_rss_sources_and_query,
        test_pipeline_enough_sources_skips_search,
        test_pipeline_search_supplement_mocked,
        test_pipeline_all_fail_graceful,
        test_local_fetch_rss_tool,
        test_normalize_items_tool,
        test_enrich_metadata_with_mock_llm,
        test_pipeline_offline_integration,
    ]
    passed = 0
    failed = 0
    for test in tests:
        try:
            test()
            passed += 1
        except Exception as exc:
            failed += 1
            print(f"  [FAIL] {test.__name__}: {exc}")
            import traceback
            traceback.print_exc()
    print(f"\n结果: {passed} 通过, {failed} 失败, 共 {len(tests)} 项")
    return failed == 0


if __name__ == "__main__":
    sys.exit(0 if main() else 1)
