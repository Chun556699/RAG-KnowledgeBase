"""Zero-dependency Chinese/English hybrid tokenizer with domain glossary FMM.

Why not `jieba` directly on Serverless Python 3.12+?
1. Legacy `jieba` imports `pkg_resources` (removed in Python 3.12+ without setuptools),
   causing cold-start crashes on serverless runtimes.
2. Loading jieba's 25MB dictionary adds ~800ms cold-start latency.
3. Enterprise terms (e.g., "差旅报销", "P95", "ERR-502", "K8s", "Cross-Encoder") are
   frequently over-split without domain dictionaries.

This analyzer combines:
- Forward Maximum Matching (FMM) against built-in + per-KB custom glossary terms
- Exact preservation of technical identifiers (codes, versions, SKUs, numbers+units)
- CJK bigrams + unigrams for high-recall SQLite FTS5 BM25 matching
"""

from __future__ import annotations

import math
import re
from collections.abc import Iterable

# Built-in enterprise & engineering compound terms
DEFAULT_GLOSSARY: tuple[str, ...] = (
    "知识库",
    "混合检索",
    "向量检索",
    "稀疏检索",
    "倒排索引",
    "重排序",
    "父子分块",
    "上下文",
    "指代消解",
    "查询改写",
    "语义缓存",
    "权限控制",
    "前置过滤",
    "幻觉率",
    "忠实度",
    "召回率",
    "消融实验",
    "差旅报销",
    "住宿标准",
    "交通补贴",
    "餐饮补贴",
    "一线城市",
    "新一线城市",
    "二线城市",
    "审批流程",
    "直属主管",
    "部门总监",
    "财务复核",
    "年终奖",
    "绩效考核",
    "试用期",
    "年假",
    "病假",
    "调休",
    "加班补贴",
    "服务器",
    "微服务",
    "熔断降级",
    "限流策略",
    "令牌桶",
    "滑动窗口",
    "高可用",
    "主从切换",
    "故障演练",
    "应急响应",
    "响应时间",
    "可用性",
    "数据库",
    "连接池",
    "读写分离",
    "影子索引",
    "原子切换",
    "增量更新",
    "数据脱敏",
    "加密存储",
    "安全审计",
    "接口规范",
    "错误码",
    "超时时间",
    "重试机制",
    "指数退避",
)

_STOPWORDS: frozenset[str] = frozenset(
    {
        "的",
        "了",
        "和",
        "是",
        "在",
        "有",
        "就",
        "不",
        "人",
        "都",
        "一",
        "上",
        "也",
        "很",
        "到",
        "说",
        "要",
        "去",
        "你",
        "会",
        "着",
        "没有",
        "看",
        "好",
        "自己",
        "这",
        "那",
        "吗",
        "呢",
        "啊",
        "吧",
        "请问",
        "一下",
        "什么",
        "怎么",
        "如何",
        "哪些",
        "多少",
        "the",
        "a",
        "an",
        "is",
        "are",
        "was",
        "were",
        "of",
        "to",
        "in",
        "for",
        "on",
        "with",
        "at",
        "by",
        "from",
        "as",
        "or",
        "and",
        "be",
        "this",
        "that",
        "it",
        "what",
        "how",
    }
)

# Technical identifier pattern: ERR-502, SLA-P0, v2.1.0, bge-m3, 600元, 99.95%, HTTP_503
_TECH_TOKEN_RE = re.compile(
    r"[A-Za-z][A-Za-z0-9_.\-/]{1,31}|[0-9]+(?:\.[0-9]+)?%?"
)
_GRADE_TOKEN_RE = re.compile(r"([A-Za-z]\+?)\s*级")
_CJK_RUN_RE = re.compile(r"[\u4e00-\u9fff]+")
_EXACT_CODE_HINT_RE = re.compile(
    r'(?:["「『].+?["」』]|[A-Z]{2,}[-_]\d+|ERR[-_]?\d+|P[0-3]\b|v\d+\.\d+|99\.\d+%|HTTP\s*\d{3})',
    re.IGNORECASE,
)


def estimate_tokens(text: str) -> int:
    """Fast heuristic token estimator (~1.3 tokens per English word, ~0.75 per CJK char)."""
    if not text:
        return 0
    cjk_chars = sum(len(m.group(0)) for m in _CJK_RUN_RE.finditer(text))
    ascii_words = len(re.findall(r"[A-Za-z0-9_.\-]+", text))
    other = max(0, len(text) - cjk_chars - ascii_words * 4)
    return max(1, math.ceil(cjk_chars * 0.78 + ascii_words * 1.25 + other * 0.15))


class HybridTokenizer:
    """Domain-aware CJK + technical token analyzer for SQLite FTS5 & local embeddings."""

    def __init__(self, custom_glossary: Iterable[str] | None = None) -> None:
        terms = set(DEFAULT_GLOSSARY)
        if custom_glossary:
            for item in custom_glossary:
                cleaned = item.strip()
                if len(cleaned) >= 2:
                    terms.add(cleaned)
        self.glossary = frozenset(terms)
        self.max_term_len = max((len(t) for t in self.glossary), default=2)

    def _segment_cjk(self, run: str, *, include_bigrams: bool = True) -> list[str]:
        tokens: list[str] = []
        n = len(run)
        i = 0
        while i < n:
            matched: str | None = None
            max_span = min(self.max_term_len, n - i)
            for span in range(max_span, 1, -1):
                candidate = run[i : i + span]
                if candidate in self.glossary:
                    matched = candidate
                    break
            if matched:
                tokens.append(matched)
                if include_bigrams and len(matched) > 2:
                    for j in range(len(matched) - 1):
                        tokens.append(matched[j : j + 2])
                i += len(matched)
            else:
                if include_bigrams and i + 1 < n:
                    tokens.append(run[i : i + 2])
                ch = run[i]
                if ch not in _STOPWORDS:
                    tokens.append(ch)
                i += 1
        return tokens

    def tokenize(
        self,
        text: str,
        *,
        include_bigrams: bool = True,
        remove_stopwords: bool = False,
    ) -> list[str]:
        if not text:
            return []
        tokens: list[str] = []

        # 1. Extract technical / alphanumeric tokens preserving compound forms and subparts
        for m in _TECH_TOKEN_RE.finditer(text):
            raw = m.group(0).lower().strip("._-/")
            if not raw:
                continue
            if remove_stopwords and raw in _STOPWORDS:
                continue
            tokens.append(raw)
            # Also split hyphen/underscore/slash technical codes for flexible recall
            if any(sep in raw for sep in ("-", "_", "/", ".")):
                parts = [p for p in re.split(r"[-_/.]+", raw) if len(p) >= 2]
                for part in parts:
                    if part != raw and (not remove_stopwords or part not in _STOPWORDS):
                        tokens.append(part)

        # 1b. Extract single-letter grade/tier tokens (e.g., "S 级" -> "s级", "B+ 级" -> "b+级")
        for m in _GRADE_TOKEN_RE.finditer(text):
            tokens.append(f"{m.group(1).lower()}级")

        # 2. Extract CJK runs via glossary FMM + bigrams
        for m in _CJK_RUN_RE.finditer(text):
            run = m.group(0)
            cjk_tokens = self._segment_cjk(run, include_bigrams=include_bigrams)
            for tok in cjk_tokens:
                if remove_stopwords and tok in _STOPWORDS:
                    continue
                tokens.append(tok)

        return tokens

    def to_fts_document(self, text: str) -> str:
        """Convert document text to space-separated tokens for SQLite FTS5 indexing."""
        return " ".join(self.tokenize(text, include_bigrams=True, remove_stopwords=False))

    def to_fts_query(self, query: str) -> str:
        """Build safe FTS5 MATCH expression using OR over deduplicated high-signal terms."""
        tokens = self.tokenize(query, include_bigrams=True, remove_stopwords=True)
        if not tokens:
            tokens = self.tokenize(query, include_bigrams=True, remove_stopwords=False)
        # Prioritize longer / domain / exact alphanumeric tokens first, cap to avoid FTS query explosion
        seen: set[str] = set()
        ordered: list[str] = []
        for tok in sorted(tokens, key=lambda t: (-len(t), t)):
            safe = re.sub(r'["\'*^:()\\]', "", tok).strip()
            if not safe or safe in seen:
                continue
            seen.add(safe)
            ordered.append(f'"{safe}"')
            if len(ordered) >= 24:
                break
        return " OR ".join(ordered)

    def recommend_rrf_weights(self, query: str) -> tuple[float, float]:
        """Dynamically balance Dense vs Sparse weights based on lexical specificity.

        Exact error codes, SLA levels, quoted terms, or version identifiers benefit
        from higher BM25 weight; conceptual/semantic questions lean slightly Dense.
        """
        if _EXACT_CODE_HINT_RE.search(query):
            return (0.42, 0.58)
        digits = len(re.findall(r"\d+", query))
        if digits >= 2:
            return (0.48, 0.52)
        if len(query.strip()) <= 8:
            return (0.50, 0.50)
        return (0.60, 0.40)
