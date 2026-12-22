"""Deterministic zero-key local providers for Vercel live demos & offline CI tests.

Designed so that anyone opening the deployed Vercel demo without entering API keys
still experiences:
- Real 384-dim L2-normalized semantic-hashed vector search
- Real lexical + structural Cross-Encoder-style reranking (with optional failure simulation)
- Real evidence-grounded streaming synthesis with strict [C1] inline citations & honest refusal
"""

from __future__ import annotations

import asyncio
import hashlib
import math
import re
from collections.abc import AsyncIterator

from app.core.providers.base import RerankItem
from app.core.tokenizer import HybridTokenizer
from app.infra.vector_store import l2_normalize

# Lightweight domain concept synonym clusters to give offline Dense search true semantic lift
_CONCEPT_CLUSTERS: dict[str, tuple[str, ...]] = {
    "concept_travel_hotel": ("住宿", "酒店", "宾馆", "房费", "出差", "差旅", "每晚", "报销"),
    "concept_travel_meal": ("餐饮", "餐补", "伙食", "补贴", "每日", "出差", "报销"),
    "concept_travel_flight": ("机票", "高铁", "火车", "二等座", "经济舱", "交通", "出行"),
    "concept_approval": ("审批", "主管", "总监", "VP", "财务", "复核", "流程", "签字"),
    "concept_leave": ("年假", "病假", "请假", "调休", "司龄", "带薪", "休假"),
    "concept_bonus": ("年终奖", "绩效", "考核", "系数", "薪酬", "薪资", "激励", "S级", "A级"),
    "concept_sla": ("SLA", "可用性", "故障", "响应", "恢复", "P0", "P1", "P2", "MTTR", "99.95%"),
    "concept_rate_limit": ("限流", "QPS", "令牌桶", "熔断", "降级", "429", "ERR-429", "ERR-503"),
    "concept_db_cache": ("数据库", "索引", "连接池", "缓存", "Redis", "TTL", "读写分离", "SQLite", "Qdrant"),
    "concept_security": ("权限", "RBAC", "脱敏", "加密", "审计", "秘钥", "密钥", "注入", "隔离"),
    "concept_rag": ("检索", "分块", "重排", "向量", "BM25", "RRF", "幻觉", "溯源", "引用", "评测"),
}

_TOKEN_TO_CONCEPTS: dict[str, list[str]] = {}
for _cid, _words in _CONCEPT_CLUSTERS.items():
    for _w in _words:
        _TOKEN_TO_CONCEPTS.setdefault(_w.lower(), []).append(_cid)

_EVIDENCE_BLOCK_RE = re.compile(
    r'<evidence\s+id="(C\d+)"\s+doc="([^"]*)"\s+section="([^"]*)"\s+page="([^"]*)">\s*(.*?)\s*</evidence>',
    re.DOTALL,
)
_USER_Q_RE = re.compile(r"<user_question>\s*(.*?)\s*</user_question>", re.DOTALL)


class LocalDeterministicEmbedder:
    """Zero-dependency 384-dim feature-hashed semantic embedder."""

    provider_name = "local"
    model_name = "local-hybrid-hash-384d"

    def __init__(self, dim: int = 384, custom_glossary: list[str] | None = None) -> None:
        self.dim = dim
        self.tokenizer = HybridTokenizer(custom_glossary)

    def _hash_feature(self, key: str) -> tuple[int, float]:
        digest = hashlib.blake2b(key.encode("utf-8"), digest_size=8).digest()
        val = int.from_bytes(digest, "little")
        idx = val % self.dim
        sign = 1.0 if ((val >> 32) & 1) == 0 else -1.0
        return idx, sign

    def _embed_one(self, text: str) -> list[float]:
        vec = [0.0] * self.dim
        tokens = self.tokenizer.tokenize(text, include_bigrams=True, remove_stopwords=True)
        if not tokens:
            tokens = self.tokenizer.tokenize(text, include_bigrams=True, remove_stopwords=False)

        tf: dict[str, int] = {}
        for tok in tokens:
            tf[tok] = tf.get(tok, 0) + 1

        for tok, count in tf.items():
            weight = 1.0 + math.log(count)
            if len(tok) >= 3:
                weight *= 1.35
            idx, sign = self._hash_feature(f"tok:{tok}")
            vec[idx] += sign * weight

            # Project concept clusters for cross-word semantic similarity
            for concept in _TOKEN_TO_CONCEPTS.get(tok, ()):
                c_idx, c_sign = self._hash_feature(f"cpt:{concept}")
                vec[c_idx] += c_sign * (1.8 * math.sqrt(count))

        # Character 3-grams for fuzzy English/numeric matching
        compact = re.sub(r"\s+", " ", text.lower())
        for i in range(0, max(0, len(compact) - 2), 2):
            tri = compact[i : i + 3]
            idx, sign = self._hash_feature(f"tri:{tri}")
            vec[idx] += sign * 0.25

        return l2_normalize(vec)

    async def embed_texts(self, texts: list[str]) -> list[list[float]]:
        return [self._embed_one(t) for t in texts]


class LocalCrossEncoderReranker:
    """Fast local interaction scorer approximating Cross-Encoder query-passage relevance."""

    provider_name = "local"
    model_name = "local-interaction-reranker-v1"

    def __init__(self, custom_glossary: list[str] | None = None) -> None:
        self.tokenizer = HybridTokenizer(custom_glossary)

    def _score_pair(self, query: str, doc: str) -> float:
        q_tokens = self.tokenizer.tokenize(query, include_bigrams=True, remove_stopwords=True)
        if not q_tokens:
            return 0.0
        q_set = set(q_tokens)
        d_tokens = self.tokenizer.tokenize(doc, include_bigrams=True, remove_stopwords=False)
        d_set = set(d_tokens)
        if not d_set:
            return 0.0

        # 1. Weighted term coverage (glossary terms & exact tech codes carry highest IDF-like weight)
        total_w = 0.0
        matched_w = 0.0
        for t in q_set:
            if t in self.tokenizer.glossary:
                w = 3.0
            elif re.search(r"[0-9A-Za-z]", t) and len(t) >= 2:
                w = 2.6
            elif len(t) >= 2:
                w = 1.8
            else:
                w = 0.45
            total_w += w
            if t in d_set:
                matched_w += w
        coverage = matched_w / max(total_w, 1e-6)

        # 2. Exact contiguous phrase match bonus (ignore company/generic noise via coverage gate)
        q_lower = query.lower().strip()
        d_lower = doc.lower()
        phrase_bonus = 0.0
        for sub in re.findall(r"[\u4e00-\u9fff]{2,6}|[a-z0-9][a-z0-9_.\-]{2,20}", q_lower):
            if sub in d_lower:
                phrase_bonus += 0.055
        phrase_bonus = min(0.22, phrase_bonus)

        # 3. Section / title alignment boost (first line contains `[文档: ... | 章节: ...]`)
        header = doc.splitlines()[0].lower() if doc else ""
        header_hits = sum(1 for t in q_set if len(t) >= 2 and t in header)
        header_bonus = min(0.14, header_hits * 0.05)

        # 4. Concept cluster overlap
        q_concepts = {c for t in q_set for c in _TOKEN_TO_CONCEPTS.get(t, ())}
        d_concepts = {c for t in d_set for c in _TOKEN_TO_CONCEPTS.get(t, ())}
        concept_ratio = (len(q_concepts & d_concepts) / len(q_concepts)) if q_concepts else 0.0
        concept_bonus = 0.14 * concept_ratio

        # 5. Numeric / table signal when query asks for numbers/limits/standards
        asks_numeric = bool(re.search(r"(多少|标准|上限|金额|比例|天数|小时|分钟|ms|qps|价格|费用|系数|阈值|错误码)", query, re.I))
        has_numeric = bool(re.search(r"\d+(?:\.\d+)?(?:\s*(?:元|天|小时|分钟|秒|ms|%|倍|次|人))|\|", doc))
        numeric_bonus = 0.07 if (asks_numeric and has_numeric) else 0.0

        # Relevance gate: prevent spurious OOS hits where only 1 generic token overlaps
        signal_strength = min(1.0, (coverage * 1.9) + (concept_ratio * 0.35))
        gated_aux = (phrase_bonus + header_bonus + concept_bonus + numeric_bonus) * signal_strength
        raw = 0.62 * coverage + gated_aux
        if coverage < 0.20 and concept_ratio < 0.5:
            raw *= 0.55
        return round(min(0.99, max(0.01, raw)), 6)

    async def rerank(
        self,
        query: str,
        documents: list[str],
        *,
        top_n: int | None = None,
    ) -> list[RerankItem]:
        scored = [
            RerankItem(index=i, score=self._score_pair(query, doc))
            for i, doc in enumerate(documents)
        ]
        scored.sort(key=lambda x: x.score, reverse=True)
        return scored[:top_n] if top_n is not None else scored


class LocalGroundedLLM:
    """Deterministic zero-key grounded synthesis engine for live demos & CI tests."""

    provider_name = "local"
    model_name = "local-grounded-synthesizer-v1"

    def __init__(self, custom_glossary: list[str] | None = None) -> None:
        self.tokenizer = HybridTokenizer(custom_glossary)

    def _synthesize_grounded(self, user_prompt: str) -> str:
        evidences = _EVIDENCE_BLOCK_RE.findall(user_prompt)
        q_match = _USER_Q_RE.search(user_prompt)
        question = q_match.group(1).strip() if q_match else user_prompt.strip()

        if not evidences:
            # Handle chitchat or general prompt without retrieved evidence
            if any(g in question.lower() for g in ("你好", "hello", "hi", "你是谁", "你能做什么")):
                return (
                    "你好！我是 **VerityRAG 企业知识库智能助手**。\n\n"
                    "当前运行在**内置零密钥演示引擎**下（可在「系统设置」随时接入 DeepSeek / 硅基流动 / Qwen 等真实大模型）。"
                    "你可以直接向我提问知识库中的规章制度、技术架构、SLA 规范或跨文档对比问题，所有回答均附带可点击的原文角标溯源。"
                )
            return "当前知识库中未检索到与该问题直接相关的有效证据，为避免编造事实，我无法给出确切回答。建议补充相关文档或更换更具体的关键词重试。"

        q_tokens = set(self.tokenizer.tokenize(question, include_bigrams=True, remove_stopwords=True))
        # Score lines/sentences inside each evidence block
        extracted_points: list[tuple[float, str, str, str, str]] = []
        used_evidence_ids: set[str] = set()

        for cid, doc_title, section, page, body in evidences:
            lines = [ln.strip() for ln in body.splitlines() if ln.strip()]
            table_header = ""
            for idx, ln in enumerate(lines):
                # Track markdown table headers so extracted table rows stay readable
                if ln.startswith("|") and idx + 1 < len(lines) and re.match(r"^\|\s*:?-{2,}", lines[idx + 1]):
                    table_header = ln
                    continue
                if re.match(r"^\|\s*:?-{2,}", ln):
                    continue
                if ln.startswith("#"):
                    continue

                ln_tokens = set(self.tokenizer.tokenize(ln, include_bigrams=True, remove_stopwords=False))
                overlap = len(q_tokens & ln_tokens)
                if overlap == 0 and len(evidences) > 1:
                    continue
                score = overlap / max(1, len(q_tokens))
                if ln.startswith("|"):
                    score += 0.14
                if re.search(r"\d+", ln):
                    score += 0.08
                display_ln = ln
                if ln.startswith("|") and table_header:
                    hdr_cells = [c.strip() for c in table_header.strip("|").split("|")]
                    val_cells = [c.strip() for c in ln.strip("|").split("|")]
                    pairs = [f"{h}：**{v}**" for h, v in zip(hdr_cells, val_cells) if h and v]
                    if pairs:
                        display_ln = "；".join(pairs)
                extracted_points.append((score, cid, doc_title, section, display_ln))

        extracted_points.sort(key=lambda x: x[0], reverse=True)

        # Ensure diversity across top evidences (important for multi-hop comparison!)
        chosen: list[tuple[str, str, str, str]] = []
        per_cid_count: dict[str, int] = {}
        seen_lines: set[str] = set()
        max_per_cid = 3 if len(evidences) <= 2 else 2
        for _, cid, doc_title, section, line in extracted_points:
            if line in seen_lines:
                continue
            if per_cid_count.get(cid, 0) >= max_per_cid:
                continue
            seen_lines.add(line)
            per_cid_count[cid] = per_cid_count.get(cid, 0) + 1
            used_evidence_ids.add(cid)
            chosen.append((cid, doc_title, section, line))
            if len(chosen) >= 5:
                break

        if not chosen:
            # Fallback to concise lead excerpt of top evidence
            cid, doc_title, section, _, body = evidences[0]
            lead = " ".join(ln.strip() for ln in body.splitlines() if ln.strip())[:240]
            return f"根据《{doc_title}》（{section}）的记录：{lead} [{cid}]。"

        header_line = f"根据知识库检索到的权威文档，针对「{question}」的核心信息如下："
        bullets = []
        for cid, doc_title, section, line in chosen:
            clean_ln = re.sub(r"^[-*+]\s+", "", line).strip()
            bullets.append(f"- **[{doc_title} · {section}]** {clean_ln} [{cid}]")

        footer = (
            "\n\n> 提示：点击正文中的 `[1]`、`[2]` 引用角标可在右侧抽屉定位原文父块与检索分数跃迁。"
            "（当前由内置零密钥引擎合成；在「系统设置」填入 DeepSeek / Qwen 密钥即可切换真实大模型生成）"
        )
        return header_line + "\n\n" + "\n".join(bullets) + footer

    async def chat(
        self,
        messages: list[dict[str, str]],
        *,
        temperature: float = 0.2,
        max_tokens: int = 1200,
    ) -> str:
        user_msg = next((m["content"] for m in reversed(messages) if m.get("role") == "user"), "")
        return self._synthesize_grounded(user_msg)

    async def stream_chat(
        self,
        messages: list[dict[str, str]],
        *,
        temperature: float = 0.2,
        max_tokens: int = 1200,
    ) -> AsyncIterator[str]:
        full = await self.chat(messages, temperature=temperature, max_tokens=max_tokens)
        # Emit smooth chunks for authentic SSE streaming experience
        step = 18
        for i in range(0, len(full), step):
            yield full[i : i + step]
            await asyncio.sleep(0.012)
