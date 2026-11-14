"""真实数据流检查：去重中间区间（0.70–0.88）的 LLM 仲裁分支。

真实 bge 编码 + 真实 Chroma，只有 LLM 是本文件里的确定性假 provider：
它按预设返回 `[true]` 或 `[false]`，绝不联网。
检查两件事：仲裁说"重复"时必须记成 llm_adjudication 并去掉后一条；
仲裁说"不重复"时必须两条都留下。两边都断言，避免"总是判重"也能过。
"""

import math

from tools.fc_tools import normalize_items, deduplicate
from utils.embedding import EmbeddingModel
from models.vector_store import VectorStore


NAME = "dedup/llm-arbitration"
DESCRIPTION = (
    "真实 bge 造出 0.70–0.88 中间区间：假 LLM 判重 → 记为 llm_adjudication 并去重；"
    "假 LLM 判不重 → 两条都保留"
)

# 这两条的向量相似度落在中间区间，靠真实模型算出来，不是手工编的向量
PAIR = [
    {
        "title": "AI 大模型取得突破性进展",
        "summary": "研究人员宣布在大型语言模型训练效率方面取得重大突破",
        "url": "https://example.com/mid-a",
        "source": "a",
    },
    {
        "title": "AI 大模型训练效率再创新高",
        "summary": "研究团队称训练成本下降四成",
        "url": "https://example.com/mid-b",
        "source": "b",
    },
    {
        "title": "Python 3.14 正式发布",
        "summary": "Python 社区发布了新版解释器",
        "url": "https://example.com/mid-c",
        "source": "c",
    },
]


class StubLLM:
    """确定性假 provider：chat() 永远返回预设的 JSON 数组，并记下被调用次数。"""

    def __init__(self, verdict: bool):
        self.verdict = verdict
        self.calls = 0
        self.last_prompt = ""

    def chat(self, messages, **kwargs):
        self.calls += 1
        self.last_prompt = messages[-1]["content"] if messages else ""
        return f"[{str(self.verdict).lower()}]"


def _cosine(vec_a, vec_b) -> float:
    dot = sum(a * b for a, b in zip(vec_a, vec_b))
    mag_a = math.sqrt(sum(a * a for a in vec_a))
    mag_b = math.sqrt(sum(b * b for b in vec_b))
    return dot / (mag_a * mag_b) if mag_a * mag_b > 0 else 0.0


def _items():
    return normalize_items([dict(entry) for entry in PAIR])


def _mid_pair_score(items, encoding):
    """先确认这对条目真的落在中间区间，漂出区间时给出清楚的报错而不是误判。"""
    sims = {}
    for i in range(len(items)):
        for j in range(i + 1, len(items)):
            sims[(i, j)] = _cosine(encoding[i], encoding[j])
    return sims


def run(ctx):
    embedding_model = EmbeddingModel()
    items = _items()
    documents = [f"{item['title']} {item['summary']}" for item in items]
    encoding = embedding_model.encode(documents).tolist()
    sims = _mid_pair_score(items, encoding)
    mid_sim = sims[(0, 1)]
    assert 0.70 < mid_sim < 0.88, (
        f"构造的条目对相似度 {mid_sim:.4f} 不在中间区间 (0.70, 0.88) 内，"
        f"本检查覆盖不到 LLM 仲裁分支；全部相似度: "
        f"{ {k: round(v, 4) for k, v in sims.items()} }"
    )
    ctx["log"](f"中间区间相似度: 0.0↔0.1 = {mid_sim:.4f}（0.70 < x < 0.88）")

    def _dedup(verdict, tag):
        stub = StubLLM(verdict)
        vector_store = VectorStore(
            persist_dir=str(ctx["chroma_dir"] / tag),
            embedding_fn=embedding_model.encode,
        )
        vector_store.init_collections()
        return stub, deduplicate(
            _items(),
            vector_store=vector_store,
            embedding_model=embedding_model,
            llm_provider=stub,
            threshold_high=0.88,
            threshold_low=0.70,
            max_llm_adjudications=20,
        )

    # --- 仲裁判"重复"：必须记成 llm_adjudication，且后一条被去掉 ---
    stub_dup, (unique_dup, pairs_dup) = _dedup(True, "dup")
    assert stub_dup.calls >= 1, "中间区间的 pair 未进入 LLM 仲裁（provider 一次都没被调用）"
    assert "YES" not in stub_dup.last_prompt, "裁决 prompt 异常"
    assert len(pairs_dup) == 1, f"仲裁判重后应记 1 条重复关系，实际 {len(pairs_dup)} 条: {pairs_dup}"
    assert pairs_dup[0]["dedup_method"] == "llm_adjudication", (
        f"仲裁判重应记为 llm_adjudication，实际 {pairs_dup[0]['dedup_method']}"
    )
    assert abs(pairs_dup[0]["similarity_score"] - mid_sim) < 1e-6, (
        "记录的相似度与真实向量算出的不一致"
    )
    assert len(unique_dup) == 2, f"仲裁判重后应保留 2 条，实际 {len(unique_dup)} 条"
    ctx["log"](
        f"仲裁=true → 保留 {len(unique_dup)} 条，方法 {pairs_dup[0]['dedup_method']}，"
        f"相似度 {pairs_dup[0]['similarity_score']:.4f}"
    )

    # --- 仲裁判"不重复"：两条都必须留下，且不产生任何重复关系 ---
    stub_keep, (unique_keep, pairs_keep) = _dedup(False, "keep")
    assert stub_keep.calls >= 1, "中间区间的 pair 未进入 LLM 仲裁（provider 一次都没被调用）"
    assert pairs_keep == [], f"仲裁判不重时不应记录重复关系，实际 {pairs_keep}"
    assert len(unique_keep) == 3, f"仲裁判不重时应保留 3 条，实际 {len(unique_keep)} 条"
    ctx["log"](f"仲裁=false → 保留 {len(unique_keep)} 条，重复关系 0 条")
