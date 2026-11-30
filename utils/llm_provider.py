"""
FeedLens LLM Provider abstraction layer.

Provides a unified LLM call interface, supporting:
  - DeepSeek Chat (primary, OpenAI-compatible)
  - Offline deterministic provider (no API key, no network)
  - Reserved fallback extension point

Usage:
    from utils.llm_provider import LLMProvider, DeepSeekProvider
    llm = DeepSeekProvider(api_key="...", model="deepseek-chat")
    reply = llm.chat([{"role": "user", "content": "Hello"}])
"""
import json
import os
import re
from datetime import datetime
from abc import ABC, abstractmethod
from openai import OpenAI


class LLMNotConfigured(RuntimeError):
    """未配置 LLM 凭据时抛出（替代 openai 库的 OpenAIError）。"""


class LLMProvider(ABC):
    """LLM 调用抽象接口。"""

    @abstractmethod
    def chat(
        self,
        messages: list[dict],
        temperature: float = 0.7,
        max_tokens: int = 4096,
        **kwargs,
    ) -> str:
        """发送对话消息，返回文本回复。"""
        ...

    @abstractmethod
    def chat_with_tools(
        self,
        messages: list[dict],
        tools: list[dict],
        temperature: float = 0.7,
        max_tokens: int = 4096,
        **kwargs,
    ) -> dict:
        """发送对话消息并支持 Function Calling，返回 OpenAI 格式响应。"""
        ...


class DeepSeekProvider(LLMProvider):
    """DeepSeek Chat 实现（OpenAI 兼容接口）。

    OpenAI 客户端惰性创建：构造时不建连接，首次 chat()/chat_with_tools() 才创建。
    """

    def __init__(
        self,
        api_key: str,
        base_url: str = "https://api.deepseek.com/v1",
        model: str = "deepseek-chat",
    ):
        self.api_key = api_key or ""
        self.base_url = base_url
        self.model = model
        self.client = None

    def _ensure_client(self):
        """首次调用时才创建 OpenAI 客户端；无 Key 抛自有异常。"""
        if self.client is None:
            if not self.api_key:
                raise LLMNotConfigured(
                    "LLM 未配置：请在 config/config.yaml 的 llm.deepseek.api_key "
                    "或环境变量 DEEPSEEK_API_KEY 中提供 API Key"
                )
            self.client = OpenAI(api_key=self.api_key, base_url=self.base_url)
        return self.client

    def chat(
        self,
        messages: list[dict],
        temperature: float = 0.7,
        max_tokens: int = 4096,
        **kwargs,
    ) -> str:
        response = self._ensure_client().chat.completions.create(
            model=self.model,
            messages=messages,
            temperature=temperature,
            max_tokens=max_tokens,
            **kwargs,
        )
        return response.choices[0].message.content

    def chat_with_tools(
        self,
        messages: list[dict],
        tools: list[dict],
        temperature: float = 0.7,
        max_tokens: int = 4096,
        tool_choice: str = "required",
        **kwargs,
    ) -> dict:
        """发送对话消息并支持 Function Calling。

        Args:
            tool_choice: 工具选择策略，默认 "required" 强制调用工具。
                         设为 "auto" 可恢复为模型自主决定。
                         设为 None 时不传 tool_choice 参数（完全由模型决定）。
        """
        create_kwargs = {
            "model": self.model,
            "messages": messages,
            "tools": tools,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "extra_body": {"thinking": {"type": "disabled"}},
        }
        if tool_choice is not None:
            create_kwargs["tool_choice"] = tool_choice

        create_kwargs.update(kwargs)
        response = self._ensure_client().chat.completions.create(**create_kwargs)
        return response.model_dump()


# ============================================================
# LLMRouter — 模型回退链（P4）
# ============================================================

class LLMRouter(LLMProvider):
    """按顺序尝试多个 Provider，首个成功即返回；全部失败才抛。

    用于主 LLM 不可用时自动回退到备用 Provider，避免全链路降级。
    """

    def __init__(self, providers: list[LLMProvider], names: list[str] = None):
        self._providers = providers
        self._names = names or [getattr(p, "model", f"provider_{i}") for i, p in enumerate(providers)]

    def chat(self, messages: list[dict], temperature: float = 0.7, max_tokens: int = 4096, **kwargs) -> str:
        last_err = None
        for i, p in enumerate(self._providers):
            try:
                return p.chat(messages, temperature=temperature, max_tokens=max_tokens, **kwargs)
            except Exception as e:
                name = self._names[i] if i < len(self._names) else f"provider_{i}"
                print(f"[llm_router] {name} 调用失败: {e}，尝试下一个", flush=True)
                last_err = e
        raise RuntimeError(f"所有 LLM Provider 均失败，最后错误: {last_err}")

    def chat_with_tools(self, messages: list[dict], tools: list[dict], temperature: float = 0.7, max_tokens: int = 4096, **kwargs) -> dict:
        last_err = None
        for i, p in enumerate(self._providers):
            try:
                return p.chat_with_tools(messages, tools, temperature=temperature, max_tokens=max_tokens, **kwargs)
            except Exception as e:
                name = self._names[i] if i < len(self._names) else f"provider_{i}"
                print(f"[llm_router] {name} (tools) 调用失败: {e}，尝试下一个", flush=True)
                last_err = e
        raise RuntimeError(f"所有 LLM Provider 均失败，最后错误: {last_err}")


# ============================================================
# OfflineProvider — 无 Key / 断网时的确定性实现
# ============================================================

OFFLINE_BANNER = "[llm] offline provider (no api key)"
_offline_banner_printed = False


def _join_messages(messages: list[dict]) -> str:
    parts = []
    for msg in messages or []:
        content = msg.get("content") if isinstance(msg, dict) else None
        if isinstance(content, str):
            parts.append(content)
    return "\n".join(parts)


def _parse_briefing_items(prompt: str) -> list[dict]:
    """从 _build_briefing_prompt 生成的条目块中还原条目（离线简报用）。"""
    pattern = re.compile(
        r"^\[([^\]]+)\]\s*(.+?)\n"
        r"\s*摘要:\s*(.*?)\n"
        r"\s*来源:\s*(.*?)\s*\|\s*"
        r"时间:\s*(.*?)\s*\|\s*"
        r"链接:\s*(.*?)\s*\|\s*"
        r"重要性:\s*(.+?)\s*$",
        re.MULTILINE,
    )
    items = []
    for m in pattern.finditer(prompt):
        importance_raw = m.group(7)
        try:
            importance = float(importance_raw.split("/")[0].strip())
        except ValueError:
            importance = 3.0
        items.append({
            "id": m.group(1).strip(),
            "title": m.group(2).strip(),
            "summary": m.group(3).strip()[:200],
            "source": m.group(4).strip(),
            "published_at": m.group(5).strip(),
            "importance": importance,
            "url": m.group(6).strip(),
        })
    return items


def _offline_briefing_json(prompt: str) -> str:
    items = _parse_briefing_items(prompt)
    if not items:
        return json.dumps({
            "title": "离线简报",
            "summary": "离线模式下未从提示词中解析到条目。",
            "items": [],
            "generated_at": datetime.now().isoformat(),
        }, ensure_ascii=False)
    return json.dumps({
        "title": f"离线简报：{items[0]['title'][:20]}等 {len(items)} 条",
        "summary": f"本次共聚合 {len(items)} 条与用户目标相关的新闻，由离线确定性 Provider 生成。",
        "items": items,
        "generated_at": datetime.now().isoformat(),
    }, ensure_ascii=False)


def _offline_chat_text(prompt: str) -> str:
    """按提示词形态返回确定性 JSON，保证上层解析器可解析。"""
    if "请判断以下" in prompt and "对新闻条目" in prompt:
        n = len(re.findall(r"--- 第 \d+ 对", prompt)) or 1
        return json.dumps([False] * n, ensure_ascii=False)

    if "请回答 YES 或 NO" in prompt:
        return "NO"

    if "评估以下新闻简报的质量" in prompt:
        n = len(re.findall(r"^\[\d+\] ", prompt, re.MULTILINE)) or 1
        return json.dumps({"relevance": [0.8] * n, "contradictions": []}, ensure_ascii=False)

    if "生成一份结构化 JSON 简报" in prompt:
        return _offline_briefing_json(prompt)

    if "从用户目标中提取结构化信息" in prompt:
        return json.dumps({
            "topics": ["科技"],
            "keywords": ["AI", "大模型"],
            "preferred_sources": [],
        }, ensure_ascii=False)

    if "提取元数据" in prompt or "请分析以下新闻条目" in prompt:
        n = len(re.findall(r"^条目 \d+:", prompt, re.MULTILINE)) or 1
        return json.dumps(
            [{"category": "其他", "keywords": "", "importance": 0.5}] * n,
            ensure_ascii=False,
        )

    if "sub_agent_plan" in prompt:
        return json.dumps({
            "sub_agent_plan": [
                {"agent": "Collection", "params": {}},
                {"agent": "Ranking", "params": {}},
                {"agent": "Briefing", "params": {}},
            ],
            "reason": "离线确定性编排：执行标准三段流程",
            "push_immediate": False,
        }, ensure_ascii=False)

    if "next_node" in prompt:
        return json.dumps({"next_node": "planner", "reason": "offline deterministic"}, ensure_ascii=False)

    return "{}"


class OfflineProvider(LLMProvider):
    """无 API Key / 断网时的确定性 Provider：不联网，输出可被上层 JSON 解析。"""

    model = "offline-deterministic"

    def chat(
        self,
        messages: list[dict],
        temperature: float = 0.7,
        max_tokens: int = 4096,
        **kwargs,
    ) -> str:
        return _offline_chat_text(_join_messages(messages))

    def chat_with_tools(
        self,
        messages: list[dict],
        tools: list[dict],
        temperature: float = 0.7,
        max_tokens: int = 4096,
        tool_choice: str = "required",
        **kwargs,
    ) -> dict:
        names = []
        for tool in tools or []:
            fn = tool.get("function", {}) if isinstance(tool, dict) else {}
            if fn.get("name"):
                names.append(fn["name"])

        called = set()
        for msg in messages or []:
            if not isinstance(msg, dict):
                continue
            for tc in msg.get("tool_calls") or []:
                fn = tc.get("function", {}) if isinstance(tc, dict) else {}
                if fn.get("name"):
                    called.add(fn["name"])

        target = None
        for candidate in ("deduplicate", "rank_items", "generate_briefing"):
            if candidate in names and candidate not in called:
                target = candidate
                break
        if target is None:
            target = "finish_task" if "finish_task" in names else (names[0] if names else "finish_task")

        if target == "finish_task":
            arguments = json.dumps({"summary": "离线确定性完成", "status": "success"}, ensure_ascii=False)
        else:
            arguments = "{}"

        return {
            "id": f"offline-call-{len(called) + 1}",
            "choices": [{
                "index": 0,
                "finish_reason": "tool_calls",
                "message": {
                    "role": "assistant",
                    "content": None,
                    "tool_calls": [{
                        "id": f"offline-call-{len(called) + 1}",
                        "type": "function",
                        "function": {"name": target, "arguments": arguments},
                    }],
                },
            }],
            "model": self.model,
        }


def build_provider(config: dict | None = None) -> LLMProvider:
    """统一选择 Provider：配了 Key 用 DeepSeek（含回退链），没配 Key 用 Offline。"""
    global _offline_banner_printed

    if config is None:
        from utils.config import load_config
        config = load_config()

    llm_cfg = (config or {}).get("llm", {}) or {}
    primary_cfg = llm_cfg.get("deepseek", {}) or {}
    api_key = (primary_cfg.get("api_key") or "").strip()

    # 演示/离线模式：FEEDLENS_OFFLINE=1 时强制使用确定性 OfflineProvider，
    # 即使 .env 里残留了失效 Key 也不联网、不重试（供 demo.cmd / Docker 一键演示用）。
    if os.environ.get("FEEDLENS_OFFLINE", "").strip().lower() in ("1", "true", "yes", "on"):
        if not _offline_banner_printed:
            print(OFFLINE_BANNER + " (FEEDLENS_OFFLINE)", flush=True)
            _offline_banner_printed = True
        return OfflineProvider()

    if not api_key:
        if not _offline_banner_printed:
            print(OFFLINE_BANNER, flush=True)
            _offline_banner_printed = True
        return OfflineProvider()

    providers = [DeepSeekProvider(
        api_key=api_key,
        base_url=primary_cfg.get("base_url", "https://api.deepseek.com/v1"),
        model=primary_cfg.get("model", "deepseek-chat"),
    )]
    names = ["deepseek_primary"]

    fallback_cfg = llm_cfg.get("fallback", {}) or {}
    fallback_key = (fallback_cfg.get("api_key") or "").strip()
    if fallback_key:
        providers.append(DeepSeekProvider(
            api_key=fallback_key,
            base_url=fallback_cfg.get("base_url", "https://api.deepseek.com/v1"),
            model=fallback_cfg.get("model", "deepseek-chat"),
        ))
        names.append("deepseek_fallback")

    if len(providers) == 1:
        return providers[0]
    return LLMRouter(providers, names=names)
