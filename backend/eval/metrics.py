"""RAG 评估指标：检索质量 + 生成质量"""

from backend.services.llm import load_llm


def _llm():
    return load_llm(max_tokens=256)


def _parse_judge_score(value):
    """Invalid judge output is a scoring failure, not an answer score of zero."""
    try:
        score = float(value)
    except (ValueError, TypeError):
        raise ValueError("Invalid judge score") from None
    if score not in (0.0, 0.5, 1.0):
        raise ValueError("Invalid judge score")
    return score


def _normalize_source(src: str) -> str:
    """提取文件名，忽略路径前缀：'./knowledge\\售后政策.pdf' → '售后政策.pdf'"""
    return src.replace("\\", "/").rsplit("/", 1)[-1].lower().strip()


# ── 检索指标 ──

def hit_rate(retrieved_sources: list[str], expected_sources: list[str], *, normalize=True) -> float:
    """命中率：检索结果中是否包含至少一个期望来源"""
    key = _normalize_source if normalize else lambda value: value
    retrieved_set = set(key(s) for s in retrieved_sources)
    expected_set = set(key(s) for s in expected_sources)
    return 1.0 if retrieved_set & expected_set else 0.0


def mrr(retrieved_sources: list[str], expected_sources: list[str], *, normalize=True) -> float:
    """倒数排名（MRR）：期望来源在检索结果中的排名倒数"""
    key = _normalize_source if normalize else lambda value: value
    expected_set = set(key(s) for s in expected_sources)
    for i, src in enumerate(retrieved_sources):
        if key(src) in expected_set:
            return 1.0 / (i + 1)
    return 0.0


REQUIREMENT_METRICS = ("search_requirement_coverage", "context_requirement_coverage",
                       "search_requirements_complete", "context_requirements_complete")


def evidence_requirement_scores(groups, searched, context):
    """All groups required; alternatives within one group are interchangeable.

    Only metadata identity is matched. A matching document does not establish
    that a particular clause is present, applicable, or supports the answer.
    """
    result = {key: None for key in REQUIREMENT_METRICS}
    result.update(required_evidence_groups=groups, requirement_matches=[])
    if not groups:
        return result
    for index, group in enumerate(groups):
        kind = group["kind"]
        normalize = _normalize_source if kind == "source" else lambda value: value
        expected = {normalize(value) for value in group["any_of"]}
        match = {"group_index": index}
        for scope, rows in (("search", searched), ("context", context)):
            actual = {normalize(row[kind]) for row in rows if row.get(kind)}
            match[scope + "_matches"] = sorted(expected & actual)
        result["requirement_matches"].append(match)
    for scope in ("search", "context"):
        hits = sum(bool(match[scope + "_matches"]) for match in result["requirement_matches"])
        result[scope + "_requirement_coverage"] = hits / len(groups)
        result[scope + "_requirements_complete"] = float(hits == len(groups))
    return result


def keyword_coverage(answer: str, keywords: list[str]) -> float:
    """关键词覆盖率：答案中包含了多少期望关键词"""
    if not keywords:
        return 1.0
    answer_lower = answer.lower()
    hits = sum(1 for kw in keywords if kw.lower() in answer_lower)
    return hits / len(keywords)


# ── 生成质量指标（LLM-as-Judge）──

FAITHFULNESS_PROMPT = """你是一个忠实度评估专家。请判断以下回答是否完全基于提供的参考资料。

【参考资料】
{context}

【回答】
{answer}

评分标准：
- 如果回答中的所有信息都能在参考资料中找到依据，返回 1
- 如果回答包含参考资料中没有的信息（编造），返回 0
- 如果部分有依据部分编造，返回 0.5

只返回数字（0、0.5 或 1），不要解释。"""


def faithfulness(context: str, answer: str) -> float:
    """忠实度：回答是否基于参考资料，不包含编造信息"""
    llm = _llm()
    prompt = FAITHFULNESS_PROMPT.format(context=context, answer=answer)
    result = llm.invoke(prompt).content.strip()
    return _parse_judge_score(result)


RELEVANCE_PROMPT = """你是一个相关性评估专家。请判断以下回答是否准确回答了用户的问题。

【用户问题】
{question}

【回答】
{answer}

评分标准：
- 如果回答准确回答了问题，返回 1
- 如果回答与问题相关但不完全准确，返回 0.5
- 如果回答与问题无关或答非所问，返回 0

只返回数字（0、0.5 或 1），不要解释。"""


def answer_relevance(question: str, answer: str) -> float:
    """答案相关性：回答是否准确回答了问题"""
    llm = _llm()
    prompt = RELEVANCE_PROMPT.format(question=question, answer=answer)
    result = llm.invoke(prompt).content.strip()
    return _parse_judge_score(result)
