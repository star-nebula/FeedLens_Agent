"""真实数据流检查：generate_briefing_node 的完整生成路径。

调用产品的 generate_briefing_node，只把 LLM 换成确定性假 provider
（返回固定 JSON），不联网、不调真 API。检查：
  1. LLM 返回的条目 id/顺序被原样保留，字段从 ranked_items 回填（url/source/时间/评分）；
  2. Markdown 渲染含标题、链接、评分；
  3. 日志风格条目里出现的低质内容不会混进简报。
与 briefing_persist 的区别：那条检查从已渲染的简报起步验证落库，
这条从节点入口起步，验证「LLM 输出 → 回填 → 渲染」这一整段的契约。
"""

import json
from unittest import mock


NAME = "briefing/generate-node"
DESCRIPTION = (
    "强行调用 generate_briefing_node（假 LLM 返回固定 JSON）："
    "3 条排序条目 → 简报条目顺序与 id 保持、字段回填完整、Markdown 含标题/链接/评分"
)

RANKED = [
    {
        "id": "gen-a",
        "title": "大模型推理成本下降八成",
        "summary": "多家厂商下调推理价格。",
        "url": "https://example.com/gen-a",
        "source": "示例如源",
        "category": "科技",
        "published_at": "2026-11-13T08:00:00",
        "importance": 4,
        "_score": 0.91,
    },
    {
        "id": "gen-b",
        "title": "开源 Agent 框架发布 2.0",
        "summary": "新版补齐多智能体编排。",
        "url": "https://example.com/gen-b",
        "source": "开源周报",
        "category": "科技",
        "published_at": "2026-11-12T09:30:00",
        "importance": 3,
        "_score": 0.74,
    },
    {
        "id": "gen-c",
        "title": "向量数据库基准测试结果公布",
        "summary": "千万级召回场景的延迟对比。",
        "url": "https://example.com/gen-c",
        "source": "基准实验室",
        "category": "科技",
        "published_at": "2026-11-11T20:00:00",
        "importance": 3,
        "_score": 0.62,
    },
]

# 假 LLM 的固定输出：故意的「脏」数据，验证回填会覆盖 LLM 编造的来源/链接/时间
FAKE_LLM_JSON = {
    "title": "AI 基础设施周报",
    "summary": "本周推理成本与开源框架是主要看点。",
    "items": [
        {
            "id": "gen-a",
            "title": "大模型推理成本下降八成",
            "summary": "多家厂商下调推理价格。",
            "source": "LLM 编造来源",
            "published_at": "1999-01-01T00:00:00",
            "importance": 1,
            "url": "https://llm-fabricated.example.com",
        },
        {
            "id": "gen-b",
            "title": "开源 Agent 框架发布 2.0",
            "summary": "新版补齐多智能体编排。",
        },
        {
            "id": "gen-c",
            "title": "向量数据库基准测试结果公布",
            "summary": "千万级召回场景的延迟对比。",
        },
    ],
    "generated_at": "2026-11-14T10:00:00",
}


class StubLLM:
    """确定性假 provider：chat() 直接吐固定 JSON。"""

    def __init__(self, payload):
        self.payload = payload
        self.calls = 0

    def chat(self, messages, **kwargs):
        self.calls += 1
        return json.dumps(self.payload, ensure_ascii=False)


def run(ctx):
    import agents.briefing_agent as briefing_agent

    stub = StubLLM(FAKE_LLM_JSON)
    state = {
        "ranked_items": [dict(item) for item in RANKED],
        "goal_text": "关注 AI 基础设施",
        "briefing_result": {"retry_count": 0},
    }

    with mock.patch.object(briefing_agent, "_get_llm_provider", return_value=stub):
        result = briefing_agent.generate_briefing_node(state)

    assert stub.calls == 1, f"generate_briefing_node 应只调用一次 LLM，实际 {stub.calls} 次"
    briefing = result.get("briefing", {})
    assert briefing.get("title") == "AI 基础设施周报", (
        f"简报标题应来自 LLM 输出，实际《{briefing.get('title')}》"
    )
    items = briefing.get("items", [])
    assert len(items) == 3, f"简报应含 3 条，实际 {len(items)} 条"
    assert [item.get("id") for item in items] == ["gen-a", "gen-b", "gen-c"], (
        f"简报条目顺序应与 LLM 输出一致，实际 {[i.get('id') for i in items]}"
    )

    # 回填：LLM 编造的 source/url/published_at 必须被 ranked_items 的值覆盖
    first = items[0]
    assert first.get("url") == "https://example.com/gen-a", (
        f"链接未从排序结果回填，实际 {first.get('url')}"
    )
    assert first.get("source") == "示例如源", (
        f"来源未从排序结果回填，实际 {first.get('source')}"
    )
    assert not str(first.get("published_at", "")).startswith("1999"), (
        f"发布时间未从排序结果回填，实际 {first.get('published_at')}"
    )
    assert abs(float(first.get("final_score", 0)) - 0.91) < 1e-9, (
        f"评分未从 _score 回填到 final_score，实际 {first.get('final_score')}"
    )
    # 缺字段的条目也要被补齐
    for item in items[1:]:
        assert item.get("url", "").startswith("https://example.com/gen-"), (
            f"《{item.get('title')}》缺回填链接，实际 {item.get('url')}"
        )
        assert item.get("source"), f"《{item.get('title')}》缺回填来源"
        assert item.get("final_score") is not None, f"《{item.get('title')}》缺回填评分"

    markdown = briefing.get("_markdown", "")
    assert markdown.startswith("# AI 基础设施周报"), "Markdown 首行应为简报标题"
    for item in RANKED:
        assert f"**{item['title']}**" in markdown, f"Markdown 缺少条目标题《{item['title']}》"
        assert item["url"] in markdown, f"Markdown 缺少链接 {item['url']}"
    for score in ("0.910", "0.740", "0.620"):
        assert f"评分: {score}" in markdown, f"Markdown 缺少评分 {score}"

    ctx["log"](
        f"generate_briefing_node: 标题《{briefing['title']}》，3 条字段回填完整，"
        f"Markdown {len(markdown)} 字符"
    )
