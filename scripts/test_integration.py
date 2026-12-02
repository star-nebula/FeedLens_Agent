"""
FeedLens 集成测试脚本。

测试范围：
1. 全链路端到端（主 Agent StateGraph，全 mock）
2. Planner 决策场景覆盖
3. ReAct 循环上限控制
4. 去重阈值配置验证

区别于 test_main_agent.py：本测试走完整 StateGraph 而非单独节点。
"""

import sys
import os
import unittest.mock
import json
from datetime import datetime
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.stdout.reconfigure(encoding="utf-8")
sys.stderr.reconfigure(encoding="utf-8")

import agents.main_agent as ma
from agents.main_agent import planner_node, build_main_agent


def _mock_items(n: int = 5) -> list:
    now = datetime.now().isoformat()
    return [
        {
            "id": f"item_{i}",
            "title": f"测试新闻 {i}",
            "summary": f"摘要 {i}",
            "url": f"https://example.com/{i}",
            "source": "test",
            "published_at": now,
            "importance": 3,
            "category": "科技",
            "embedding": [0.1] * 384,
        }
        for i in range(1, n + 1)
    ]


def _mock_state(overrides: dict = None) -> dict:
    base = {
        "trigger_type": "daily_briefing",
        "session_id": "test_integration",
        "user_id": 1,
        "goal_text": "关注人工智能和大模型领域",
        "structured_goal": {"topics": ["AI"], "keywords": ["大模型"]},
        "goal_embedding": [0.1] * 384,
        "react_cycle_count": 0,
        "collected_items": [],
        "ranked_items": [],
        "observation_result": {},
        "feedback_history": [],
        "briefing": {},
        "briefing_result": {},
        "coordinator_observation": {},
        "push_status": "pending",
    }
    if overrides:
        base.update(overrides)
    return base


def test_planner_normal_briefing():
    print("\n[test] Planner 场景 — 正常每日简报")
    state = _mock_state({"react_cycle_count": 0, "observation_result": {}})
    plan = {"sub_agent_plan": [{"agent": "Collection", "params": {}}, {"agent": "Ranking", "params": {}}, {"agent": "Briefing", "params": {}}], "reason": "首次编排：标准每日简报流程", "push_immediate": False}
    with unittest.mock.patch("agents.main_agent._get_llm_provider", return_value=unittest.mock.MagicMock(chat=unittest.mock.MagicMock(return_value=json.dumps(plan, ensure_ascii=False)))):
        result = planner_node(state)
    agents = [p["agent"] for p in result["sub_agent_plan"]]
    assert "Collection" in agents and "Ranking" in agents and "Briefing" in agents
    assert result["planner_reason"] == "首次编排：标准每日简报流程"
    print(f"  [PASS] 计划: {agents}")


def test_planner_retry_collection():
    print("\n[test] Planner 场景 — 采集不足重试")
    state = _mock_state({
        "react_cycle_count": 1,
        "observation_result": {"suggested_action": "retry_collection"},
    })
    plan = {"sub_agent_plan": [{"agent": "Collection", "params": {"retry": True}}], "reason": "采集不足重试", "push_immediate": False}
    with unittest.mock.patch("agents.main_agent._get_llm_provider", return_value=unittest.mock.MagicMock(chat=unittest.mock.MagicMock(return_value=json.dumps(plan, ensure_ascii=False)))):
        result = planner_node(state)
    plan = result["sub_agent_plan"]
    assert len(plan) == 1 and plan[0]["agent"] == "Collection"
    assert plan[0]["params"].get("retry") is True
    print(f"  [PASS] 计划: {[p['agent'] for p in plan]}")


def test_planner_retry_ranking():
    print("\n[test] Planner 场景 — 排序不理想重排")
    state = _mock_state({
        "react_cycle_count": 1,
        "observation_result": {"suggested_action": "retry_ranking"},
    })
    plan = {"sub_agent_plan": [{"agent": "Ranking", "params": {"rerank": True}}], "reason": "排序不理想重排", "push_immediate": False}
    with unittest.mock.patch("agents.main_agent._get_llm_provider", return_value=unittest.mock.MagicMock(chat=unittest.mock.MagicMock(return_value=json.dumps(plan, ensure_ascii=False)))):
        result = planner_node(state)
    plan = result["sub_agent_plan"]
    assert len(plan) == 1 and plan[0]["agent"] == "Ranking"
    assert plan[0]["params"].get("rerank") is True
    print(f"  [PASS] 计划: {[p['agent'] for p in plan]}")


def test_planner_react_rethink():
    print("\n[test] Planner ReAct 再思考")
    state = _mock_state({
        "react_cycle_count": 1,
        "observation_result": {"needs_retry": True, "suggested_action": "continue"},
    })
    plan = {"sub_agent_plan": [{"agent": "Collection", "params": {}}, {"agent": "Ranking", "params": {}}], "reason": "ReAct 再思考", "push_immediate": False}
    with unittest.mock.patch("agents.main_agent._get_llm_provider", return_value=unittest.mock.MagicMock(chat=unittest.mock.MagicMock(return_value=json.dumps(plan, ensure_ascii=False)))):
        result = planner_node(state)
    agents = [p["agent"] for p in result["sub_agent_plan"]]
    assert "Collection" in agents and "Ranking" in agents
    print(f"  [PASS] ReAct cycle=1, 计划: {agents}")


def test_react_continue_under_limit():
    print("\n[test] ReAct — needs_retry=True 且 cycle<3 → 继续")
    state = _mock_state({"react_cycle_count": 1, "observation_result": {"needs_retry": True}})
    result = ma.router_node(state)
    assert result["router_decision"]["next_node"] == "planner"
    print("  [PASS] 继续执行 planner")


def test_react_stop_at_limit():
    print("\n[test] ReAct — needs_retry=False → 结束")
    state = _mock_state({"react_cycle_count": 2, "observation_result": {"needs_retry": False}})
    result = ma.router_node(state)
    assert result["router_decision"]["next_node"] == "coordinator_reflect"
    print("  [PASS] 进入 coordinator_reflect")


def test_dedup_threshold_config():
    print("\n[test] 去重阈值配置")
    calib_path = os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        "data", "dedup_calibration.json",
    )
    if os.path.exists(calib_path):
        with open(calib_path, "r", encoding="utf-8") as f:
            calib = json.load(f)
        threshold = calib.get("threshold") or calib.get("optimal_threshold")
        assert threshold is not None, "缺少 threshold 字段"
        assert 0.0 <= threshold <= 1.0, f"阈值超出范围: {threshold}"
        print(f"  [PASS] 阈值: {threshold}, F1: {calib.get('optimal_f1', 'N/A')}")
    else:
        print("  [PASS] 校准文件不存在，使用默认阈值 0.88")

def test_full_pipeline():
    print("\n[test] 全链路端到端（主 Agent StateGraph + 全部 mock）")
    items = _mock_items(10)
    state = _mock_state({"goal_text": "关注 AI 技术进展"})
    original_notifications = Path("data/notifications.jsonl")

    def _notification_line_count(path: Path) -> int:
        """通知队列行数；文件不存在时按 0 条处理（该文件已不跟踪，干净 clone 下不存在）。"""
        if not path.exists():
            return 0
        return len(path.read_text(encoding="utf-8").splitlines())

    if not original_notifications.exists():
        print(
            f"  [info] 通知队列 {original_notifications} 不存在，按 0 条推送记录处理"
            "（push 已 mock 不会新增；干净 clone/CI 下属正常）"
        )
    notification_lines_before = _notification_line_count(original_notifications)
    push_mock = unittest.mock.MagicMock(return_value=True)

    class FakeLLM:
        def chat(self, messages, **kwargs):
            text = "\n".join(message.get("content", "") for message in messages)
            if "提取结构化信息" in text:
                return {
                    "content": '{"topics":["AI"],"keywords":["大模型"],"preferred_sources":[]}'
                }
            return {
                "content": (
                    '{"sub_agent_plan":['
                    '{"agent":"Collection","params":{}},'
                    '{"agent":"Ranking","params":{}},'
                    '{"agent":"Briefing","params":{}}],'
                    '"reason":"离线回归测试","push_immediate":false}'
                )
            }

    class FakeEmbedding:
        def encode(self, texts):
            return unittest.mock.MagicMock(tolist=lambda: [[0.1] * 384 for _ in texts])

    class AgentWrapper:
        def __init__(self, fn):
            self._fn = fn

        def invoke(self, current_state):
            return self._fn(current_state)

    def collection_result(current_state):
        return {"collected_items": items}

    def ranking_result(current_state):
        ranked = [{**item, "_score": 0.8} for item in items]
        return {
            "ranked_items": ranked,
            "ranking_detail": {"top_score": 0.8, "total_items": len(ranked)},
            "item_relations": [],
        }

    def briefing_result(current_state):
        briefing = {
            "title": "离线回归简报",
            "summary": "受控 mock 数据",
            "generated_at": datetime.now().isoformat(),
            "items": [
                {"id": item["id"], "title": item["title"], "summary": item["summary"]}
                for item in items
            ],
            "_markdown": "# 离线回归简报",
        }
        return {
            "briefing": briefing,
            "briefing_result": {"briefing": briefing, "brief_quality": 0.9},
            "brief_quality": 0.9,
            "quality_detail": {"score": 0.9},
        }

    def update_memory_result(current_state):
        return {"status": "completed", "execution_log": {"mock": True}}

    patches = [
        unittest.mock.patch.object(ma, "_get_llm_provider", return_value=FakeLLM()),
        unittest.mock.patch.object(ma, "db_read", return_value=[]),
        unittest.mock.patch("models.database.Database"),
        unittest.mock.patch.object(ma, "EmbeddingModel", return_value=FakeEmbedding()),
        unittest.mock.patch.object(ma, "get_context", return_value={"episodic": [], "long_term": []}),
        unittest.mock.patch.object(ma, "add_memory", return_value={"ok": True}),
        unittest.mock.patch.object(
            ma, "build_collection_agent", return_value=AgentWrapper(collection_result)
        ),
        unittest.mock.patch.object(
            ma, "build_ranking_agent", return_value=AgentWrapper(ranking_result)
        ),
        unittest.mock.patch.object(
            ma, "build_briefing_agent", return_value=AgentWrapper(briefing_result)
        ),
        unittest.mock.patch.object(ma, "update_memory_node", side_effect=update_memory_result),
        unittest.mock.patch("tools.mcp_client.push_notification", push_mock),
    ]

    for patcher in patches:
        patcher.start()
    try:
        result = build_main_agent().invoke(state)
    finally:
        for patcher in reversed(patches):
            patcher.stop()

    notification_lines_after = _notification_line_count(original_notifications)
    history = result.get("router_history", [])
    history_nodes = [entry.get("next_node") for entry in history]
    assert result["status"] == "completed"
    assert result["push_status"] == "sent"
    push_mock.assert_called_once()
    assert notification_lines_after == notification_lines_before
    assert history_nodes.count("push_notification") == 1
    assert len(history_nodes) >= 2
    assert history_nodes[-2:] == ["push_notification", "update_memory"]
    print(
        f"  [PASS] 全链路完成: push_status={result['push_status']}, "
        f"ranked_items={len(result.get('ranked_items', []))}, "
        f"router={history_nodes}"
    )


def main():
    print("=" * 60)
    print("FeedLens 集成测试")
    print("=" * 60)

    tests = [
        test_planner_normal_briefing,
        test_planner_retry_collection,
        test_planner_retry_ranking,
        test_planner_react_rethink,
        test_react_continue_under_limit,
        test_react_stop_at_limit,
        test_dedup_threshold_config,
        test_full_pipeline,
    ]

    passed = 0
    failed = 0
    for test in tests:
        try:
            test()
            passed += 1
        except Exception as e:
            failed += 1
            print(f"  [FAIL] {test.__name__}: {e}")

    print("")
    print("=" * 60)
    print(f"测试结果: {passed}/{passed + failed} 通过")
    if failed > 0:
        print(f"失败: {failed}")
    print("=" * 60)
    sys.exit(0 if failed == 0 else 1)


if __name__ == "__main__":
    main()
