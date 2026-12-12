"""Batch analysis worker node invoked in parallel via LangGraph Send."""
from __future__ import annotations

from typing import Any

from scout.agent.prompts import build_analyse_batch_messages
from scout.config import Settings
from scout.domain.schemas import (
    BatchAnalysis,
    BatchAnalysisResponse,
    HiringRequest,
    Posting,
    PostingAnalysis,
)
from scout.infra.llm_gateway import BudgetExceeded, LLMOutputError, LLMUnavailable


def make_analyse_batch_node(llm_gateway: Any, settings: Settings):
    """Return the analyse_batch Send worker bound to LLMGateway and Settings."""

    def analyse_batch(payload: dict[str, Any]) -> dict[str, Any]:
        batch_id = int(payload["batch_id"])
        request: HiringRequest = payload["request"]
        batch_postings: list[Posting] = list(payload["batch_postings"])

        ref_pairs = [(f"P{idx + 1}", posting) for idx, posting in enumerate(batch_postings)]
        valid_refs = {ref for ref, _ in ref_pairs}
        all_refs = [ref for ref, _ in ref_pairs]

        if not ref_pairs:
            return {"batch_results": [BatchAnalysis(batch_id=batch_id, items=[])]}

        messages = build_analyse_batch_messages(request, ref_pairs)
        try:
            response = llm_gateway.structured(
                BatchAnalysisResponse,
                messages,
                thinking=settings.thinking_analyse_batch,
            )
        except (BudgetExceeded, LLMOutputError, LLMUnavailable) as exc:
            return {
                "batch_results": [
                    BatchAnalysis(
                        batch_id=batch_id,
                        items=[],
                        failed=True,
                        unanalysed_refs=all_refs,
                        error=str(exc),
                    )
                ],
                "run_notes": [
                    f"Batch {batch_id} analysis failed ({exc}); "
                    f"marked {len(all_refs)} posting(s) unanalysed."
                ],
            }

        valid_items: list[PostingAnalysis] = []
        seen_refs: set[str] = set()
        ignored_refs = 0
        for item in response.items:
            ref = item.ref.strip()
            if ref not in valid_refs or ref in seen_refs:
                ignored_refs += 1
                continue
            seen_refs.add(ref)
            clean_skills = [s.strip() for s in item.skills if s.strip()][:12]
            valid_items.append(
                PostingAnalysis(ref=ref, relevant=item.relevant, skills=clean_skills)
            )

        missing_refs = [ref for ref in all_refs if ref not in seen_refs]
        run_notes: list[str] = []
        if ignored_refs:
            run_notes.append(
                f"Batch {batch_id}: ignored {ignored_refs} invalid or duplicate ref(s)."
            )
        if missing_refs:
            run_notes.append(
                f"Batch {batch_id}: model omitted {len(missing_refs)} ref(s); "
                "marked unanalysed."
            )

        update: dict[str, Any] = {
            "batch_results": [
                BatchAnalysis(
                    batch_id=batch_id,
                    items=valid_items,
                    failed=False,
                    unanalysed_refs=missing_refs,
                )
            ]
        }
        if run_notes:
            update["run_notes"] = run_notes
        return update

    return analyse_batch
