"""Deterministic skill canonicalization and once-per-posting counting."""
from __future__ import annotations

import json
import re
from collections import Counter
from functools import lru_cache
from pathlib import Path

from scout.domain.schemas import BatchAnalysis, Posting, SkillCount

_ALIAS_PATH = Path(__file__).with_name("skill_aliases.json")
_NOISE_RE = re.compile(r"[^A-Za-z0-9+#./\s-]+")
_WHITESPACE_RE = re.compile(r"\s+")


@lru_cache(maxsize=1)
def load_skill_aliases() -> dict[str, str]:
    """Load the skill canonicalization alias table from JSON."""
    raw = json.loads(_ALIAS_PATH.read_text(encoding="utf-8"))
    return {str(k).strip().lower(): str(v).strip() for k, v in raw.items()}


def _clean_raw_preserving_case(raw: str) -> str:
    cleaned = _NOISE_RE.sub(" ", raw)
    return _WHITESPACE_RE.sub(" ", cleaned).strip(" .-")


def _lookup_alias(cleaned_case: str, table: dict[str, str]) -> str | None:
    lowered = cleaned_case.lower()
    if lowered in table:
        return table[lowered]
    compact = lowered.replace("-", " ").replace("_", " ")
    compact = _WHITESPACE_RE.sub(" ", compact).strip()
    return table.get(compact)


def _format_unknown_skill(cleaned_case: str) -> str:
    compact = _WHITESPACE_RE.sub(
        " ", cleaned_case.replace("-", " ").replace("_", " ")
    ).strip()
    if any(ch.isupper() for ch in compact):
        return compact
    return " ".join(
        word.upper() if len(word) <= 2 and word.isalpha() else word.capitalize()
        for word in compact.split()
    )


def canonicalize_skill(raw: str, *, aliases: dict[str, str] | None = None) -> str:
    """Normalize punctuation noise and map via alias table, preserving raw mixed/upper case."""
    table = aliases if aliases is not None else load_skill_aliases()
    cleaned_case = _clean_raw_preserving_case(raw)
    if not cleaned_case:
        return ""
    alias_hit = _lookup_alias(cleaned_case, table)
    if alias_hit is not None:
        return alias_hit
    return _format_unknown_skill(cleaned_case)


def compute_skill_stats(
    relevant_postings: list[Posting],
    raw_skills_by_id: dict[str, list[str]],
    *,
    top_n: int = 15,
    min_postings: int = 1,
    evidence_cap: int = 50,
    aliases: dict[str, str] | None = None,
    observed_variants: dict[str, set[str]] | None = None,
    skill_posting_ids: dict[str, list[str]] | None = None,
    singleton_count_out: list[int] | None = None,
) -> tuple[list[SkillCount], list[str]]:
    """Count each canonical skill at most once per posting, keeping common raw casing."""
    table = aliases if aliases is not None else load_skill_aliases()
    group_counts: Counter[str] = Counter()
    alias_canonical_by_group: dict[str, str] = {}
    raw_casing_by_group: dict[str, Counter[str]] = {}
    group_postings: dict[str, list[str]] = {}
    evidence_ids: list[str] = []

    for posting in relevant_postings:
        raw_list = raw_skills_by_id.get(posting.id, [])
        seen_in_posting: set[str] = set()
        for raw_skill in raw_list:
            cleaned_case = _clean_raw_preserving_case(raw_skill)
            if not cleaned_case:
                continue
            alias_hit = _lookup_alias(cleaned_case, table)
            if alias_hit is not None:
                group_key = f"alias:{alias_hit}"
                alias_canonical_by_group[group_key] = alias_hit
            else:
                compact_lower = _WHITESPACE_RE.sub(
                    " ", cleaned_case.lower().replace("-", " ").replace("_", " ")
                ).strip()
                if not compact_lower:
                    continue
                group_key = f"raw:{compact_lower}"
                raw_casing_by_group.setdefault(group_key, Counter())[cleaned_case] += 1

            seen_in_posting.add(group_key)
            if observed_variants is not None:
                raw_clean = raw_skill.strip()
                if raw_clean:
                    observed_variants.setdefault(group_key, set()).add(raw_clean)

        if seen_in_posting:
            evidence_ids.append(posting.id)
            for group_key in seen_in_posting:
                group_counts[group_key] += 1
                group_postings.setdefault(group_key, []).append(posting.id)

    resolved_items: list[tuple[str, int, str]] = []
    singletons = 0
    for group_key, count in group_counts.items():
        if count == 1:
            singletons += 1
        if group_key in alias_canonical_by_group:
            display_name = alias_canonical_by_group[group_key]
        else:
            variants = raw_casing_by_group[group_key]
            best_raw = min(
                variants.items(),
                key=lambda pair: (-pair[1], pair[0] == pair[0].lower(), pair[0]),
            )[0]
            display_name = _format_unknown_skill(best_raw)
        if observed_variants is not None and group_key in observed_variants:
            observed_variants[display_name] = observed_variants.pop(group_key)
        if skill_posting_ids is not None:
            skill_posting_ids[display_name] = group_postings[group_key]
        if count >= min_postings:
            resolved_items.append((display_name, count, group_key))

    if singleton_count_out is not None:
        singleton_count_out[:] = [singletons]

    denom = len(relevant_postings)
    top_items = sorted(resolved_items, key=lambda item: (-item[1], item[0]))[:top_n]
    skills = [
        SkillCount(
            skill=name,
            n_postings=count,
            share=round(count / denom, 4) if denom > 0 else 0.0,
        )
        for name, count, _ in top_items
    ]
    return skills, evidence_ids[:evidence_cap]


def collect_skill_posting_ids(
    named_skills: list[str],
    batches: list[list[Posting]],
    batch_results: list[BatchAnalysis],
    *,
    aliases: dict[str, str] | None = None,
    cap: int = 50,
) -> list[str]:
    """Return ordered relevant posting IDs mentioning any of `named_skills`."""
    target_keys = {
        canonicalize_skill(s, aliases=aliases).lower() for s in named_skills if s.strip()
    }
    if not target_keys:
        return []
    by_batch = {b.batch_id: b for b in batch_results}
    table = aliases if aliases is not None else load_skill_aliases()
    matched_ids: list[str] = []
    seen_ids: set[str] = set()
    for batch_id, batch in enumerate(batches):
        analysis = by_batch.get(batch_id)
        if analysis is None:
            continue
        ref_map = {f"P{idx + 1}": p for idx, p in enumerate(batch)}
        for item in analysis.items:
            if not item.relevant:
                continue
            posting = ref_map.get(item.ref)
            if posting is None or posting.id in seen_ids:
                continue
            item_keys = {
                canonicalize_skill(raw, aliases=table).lower()
                for raw in item.skills
                if raw.strip()
            }
            if item_keys & target_keys:
                seen_ids.add(posting.id)
                matched_ids.append(posting.id)
                if len(matched_ids) >= cap:
                    return matched_ids
    return matched_ids
