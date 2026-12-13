"""Assess node: cheap deterministic title-token pre-filter before LLM analysis."""

from __future__ import annotations

import re
from typing import Any

from scout.agent.state import ScoutState

_TOKEN_RE = re.compile(r"[a-z0-9]+")


def tokenize_title(text: str) -> set[str]:
    """Lowercase alphanumeric tokens with simple plural trailing 's' stripped."""
    tokens: set[str] = set()
    for raw in _TOKEN_RE.findall(text.lower()):
        if len(raw) > 3 and raw.endswith("s") and not raw.endswith("ss"):
            tokens.add(raw[:-1])
        else:
            tokens.add(raw)
    return tokens


def count_prefilter_relevant(postings: list[Any], title_variants: list[str]) -> int:
    """Count postings whose title contains ALL tokens of at least one title variant."""
    variant_token_sets = [tokenize_title(v) for v in title_variants]
    variant_token_sets = [s for s in variant_token_sets if s]
    if not variant_token_sets:
        return 0

    matched = 0
    for posting in postings:
        title_tokens = tokenize_title(posting.title)
        if any(v_tokens.issubset(title_tokens) for v_tokens in variant_token_sets):
            matched += 1
    return matched


def assess(state: ScoutState) -> dict[str, Any]:
    """Compute relevant_prefilter_count from deduplicated postings and plan variants."""
    postings = list(state.get("postings", []))
    plan = state.get("plan")
    request = state.get("request")

    variants = list(plan.title_variants) if plan and plan.title_variants else []
    if not variants and request is not None:
        variants = [request.role]

    relevant_count = count_prefilter_relevant(postings, variants)
    return {"relevant_prefilter_count": relevant_count}
