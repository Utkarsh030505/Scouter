"""Deterministic skill canonicalization and once-per-posting counting."""
from __future__ import annotations

import json
import re
from collections import Counter
from functools import lru_cache
from pathlib import Path

from scout.domain.schemas import Posting, SkillCount

_ALIAS_PATH = Path(__file__).with_name("skill_aliases.json")
_NOISE_RE = re.compile(r"[^a-z0-9+#./\s-]+")
_WHITESPACE_RE = re.compile(r"\s+")


@lru_cache(maxsize=1)
def load_skill_aliases() -> dict[str, str]:
    """Load the skill canonicalization alias table from JSON."""
    raw = json.loads(_ALIAS_PATH.read_text(encoding="utf-8"))
    return {str(k).strip().lower(): str(v).strip() for k, v in raw.items()}


def canonicalize_skill(raw: str, *, aliases: dict[str, str] | None = None) -> str:
    """Normalize punctuation noise and map via alias table, title-casing unknowns."""
    table = aliases if aliases is not None else load_skill_aliases()
    cleaned = _NOISE_RE.sub(" ", raw.lower())
    cleaned = _WHITESPACE_RE.sub(" ", cleaned).strip(" .-")
    if not cleaned:
        return ""
    if cleaned in table:
        return table[cleaned]
    # Also try stripping internal hyphens/dots/slashes if exact lookup missed
    compact = cleaned.replace("-", " ").replace("_", " ")
    compact = _WHITESPACE_RE.sub(" ", compact).strip()
    if compact in table:
        return table[compact]
    return " ".join(
        word.upper() if len(word) <= 2 and word.isalpha() else word.capitalize()
        for word in compact.split()
    )


def compute_skill_stats(
    relevant_postings: list[Posting],
    raw_skills_by_id: dict[str, list[str]],
    *,
    top_n: int = 15,
    evidence_cap: int = 50,
    aliases: dict[str, str] | None = None,
    observed_variants: dict[str, set[str]] | None = None,
) -> tuple[list[SkillCount], list[str]]:
    """Count each canonical skill at most once per posting and return top skills."""
    table = aliases if aliases is not None else load_skill_aliases()
    counts: Counter[str] = Counter()
    evidence_ids: list[str] = []

    for posting in relevant_postings:
        raw_list = raw_skills_by_id.get(posting.id, [])
        seen_in_posting: set[str] = set()
        for raw_skill in raw_list:
            canonical = canonicalize_skill(raw_skill, aliases=table)
            if canonical:
                seen_in_posting.add(canonical)
                if observed_variants is not None:
                    raw_clean = raw_skill.strip()
                    if raw_clean:
                        observed_variants.setdefault(canonical, set()).add(raw_clean)
        if seen_in_posting:
            evidence_ids.append(posting.id)
            for skill in seen_in_posting:
                counts[skill] += 1

    denom = len(relevant_postings)
    top_items = sorted(counts.items(), key=lambda pair: (-pair[1], pair[0]))[:top_n]
    skills = [
        SkillCount(
            skill=skill,
            n_postings=n,
            share=round(n / denom, 4) if denom > 0 else 0.0,
        )
        for skill, n in top_items
    ]
    return skills, evidence_ids[:evidence_cap]
