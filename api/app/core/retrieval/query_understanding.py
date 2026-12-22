"""Multi-turn coreference resolution, intent routing, and multi-hop sub-query decomposition.

Single structured call when backed by a real LLM; deterministic rule-based engine
for zero-key local mode or JSON parse fallback so latency and reliability stay bounded.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Literal

from app.core.providers.base import LLMClient

_CHITCHAT_RE = re.compile(
    r"^(你好|您好|嗨|hi|hello|hey|早上好|下午好|晚上好|谢谢|感谢|你是谁|你能做什么|介绍一下你自己)[\s!！?？。.~]*$",
    re.IGNORECASE,
)
_COREF_RE = re.compile(
    r"(^那|它|它们|这个|那个|该标准|该制度|该接口|上面|刚才|前者|后者|二线呢|新一线呢|还有呢|区别|对比一下)",
    re.IGNORECASE,
)
_COMPARE_SPLIT_RE = re.compile(
    r"(?:对比|比较|区分|差异)\s*(.+?)\s*(?:和|与|跟|vs\.?|versus)\s*(.+)",
    re.IGNORECASE,
)
_AND_MULTI_RE = re.compile(
    r"(.+?)(?:和|以及|还有)(.+?)(?:分别是多少|各自|的标准|的区别|有什么不同)",
    re.IGNORECASE,
)


@dataclass
class QueryAnalysis:
    intent: Literal["kb_qa", "chitchat", "clarify"] = "kb_qa"
    standalone_query: str = ""
    sub_queries: list[str] = field(default_factory=list)
    rewritten: bool = False


def _extract_json(raw: str) -> dict | None:
    text = raw.strip()
    m = re.search(r"\{.*\}", text, re.DOTALL)
    if not m:
        return None
    try:
        return json.loads(m.group(0))
    except json.JSONDecodeError:
        return None


def _heuristic_analyze(
    query: str,
    history: list[dict[str, str]],
    *,
    enable_rewrite: bool,
) -> QueryAnalysis:
    q = query.strip()
    if _CHITCHAT_RE.match(q):
        return QueryAnalysis(intent="chitchat", standalone_query=q, sub_queries=[])

    if len(q) <= 1:
        return QueryAnalysis(intent="clarify", standalone_query=q, sub_queries=[])

    standalone = q
    rewritten = False

    if enable_rewrite and history and _COREF_RE.search(q):
        # Extract the latest user turn topic to resolve pronouns / elliptical follow-ups
        prev_users = [m["content"].strip() for m in history if m.get("role") == "user" and m.get("content")]
        if prev_users:
            last_q = prev_users[-1]
            # Extract leading topic phrase from previous question
            topic = re.sub(r"(是多少|有哪些|怎么|如何|是什么|标准|规定|上限|流程|吗|呢|\?|？).*$", "", last_q).strip()
            if topic and topic not in q:
                if re.search(r"(它|这个|那个|该标准|该制度|该接口)", q):
                    standalone = re.sub(r"(它|这个|那个|该标准|该制度|该接口)", topic, q, count=1)
                else:
                    standalone = f"{topic}：{q}"
                rewritten = standalone != q

    sub_queries: list[str] = [standalone]
    if enable_rewrite:
        cmp_match = _COMPARE_SPLIT_RE.search(standalone)
        and_match = _AND_MULTI_RE.search(standalone)
        if cmp_match:
            left = cmp_match.group(1).strip(" ？?，,")
            right = cmp_match.group(2).strip(" ？?，,有什么区别和不同")
            if left and right and len(left) <= 40 and len(right) <= 40:
                sub_queries = [standalone, left, right]
        elif and_match:
            left = and_match.group(1).strip(" ？?，,请问")
            right = and_match.group(2).strip(" ？?，,")
            if left and right and len(left) <= 40 and len(right) <= 40:
                sub_queries = [standalone, left, right]

    # Deduplicate preserving order, max 3 queries to bound latency
    deduped: list[str] = []
    for sq in sub_queries:
        if sq and sq not in deduped:
            deduped.append(sq)
    return QueryAnalysis(
        intent="kb_qa",
        standalone_query=standalone,
        sub_queries=deduped[:3],
        rewritten=rewritten,
    )


async def analyze_query(
    *,
    query: str,
    history: list[dict[str, str]],
    llm: LLMClient,
    enable_rewrite: bool = True,
) -> QueryAnalysis:
    """Resolve coreferences, classify intent, and decompose multi-hop queries."""
    heuristic = _heuristic_analyze(query, history, enable_rewrite=enable_rewrite)
    if heuristic.intent in ("chitchat", "clarify") or not enable_rewrite:
        return heuristic

    # Avoid extra LLM roundtrip in local deterministic mode or single-turn simple queries
    if llm.provider_name == "local":
        return heuristic
    if not history and not (_COMPARE_SPLIT_RE.search(query) or _AND_MULTI_RE.search(query)):
        return heuristic

    recent_turns = history[-6:]
    history_text = "\n".join(
        f"{'用户' if m['role'] == 'user' else '助手'}: {m['content'][:220]}"
        for m in recent_turns
    )
    prompt = (
        "你是企业 RAG 系统的查询理解模块。根据历史对话与当前问题，仅返回合法 JSON，不要多余解释：\n"
        '{"intent": "kb_qa|chitchat|clarify", "standalone_query": "补全指代后的独立检索问题", '
        '"sub_queries": ["子查询1", "子查询2"]}\n'
        "规则：\n"
        "1. 闲聊打招呼选 chitchat；极度歧义无法检索选 clarify；其余选 kb_qa。\n"
        "2. 若当前问题含「它/该标准/那二线呢」等指代，结合历史改写为完整独立问句。\n"
        "3. 若涉及对比或多个实体，拆成最多 3 个简洁 sub_queries；否则 sub_queries 仅含 standalone_query。\n\n"
        f"历史对话:\n{history_text or '(无)'}\n\n当前问题: {query}"
    )
    try:
        raw = await llm.chat(
            [
                {"role": "system", "content": "Output strict JSON only."},
                {"role": "user", "content": prompt},
            ],
            temperature=0.0,
            max_tokens=260,
        )
        parsed = _extract_json(raw)
        if not parsed:
            return heuristic
        intent = parsed.get("intent", "kb_qa")
        if intent not in ("kb_qa", "chitchat", "clarify"):
            intent = "kb_qa"
        standalone = str(parsed.get("standalone_query") or query).strip()
        raw_subs = parsed.get("sub_queries") or [standalone]
        subs = [str(s).strip() for s in raw_subs if str(s).strip()][:3]
        if standalone not in subs and intent == "kb_qa":
            subs.insert(0, standalone)
        return QueryAnalysis(
            intent=intent,
            standalone_query=standalone,
            sub_queries=subs[:3] if intent == "kb_qa" else [],
            rewritten=standalone != query.strip(),
        )
    except Exception:
        return heuristic
