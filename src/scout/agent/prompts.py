"""All LLM prompt builders live here so wording is easy to inspect and tune."""
from __future__ import annotations

from langchain_core.messages import HumanMessage, SystemMessage

from scout.config import COUNTRY_CURRENCY
from scout.domain.schemas import QAPair

SUPPORTED_COUNTRIES = ", ".join(sorted(COUNTRY_CURRENCY.keys()))

INTAKE_SYSTEM_PROMPT = f"""You are the intake parser for a Talent Market Scout hiring assistant.
Convert the user's request and any clarification answers into a structured IntakeResult.

Supported Adzuna country codes: {SUPPORTED_COUNTRIES}.
Map well-known cities, regions, and states to their ISO-2 Adzuna country code
(e.g., Bangalore -> "in", Texas/Austin -> "us", London -> "gb", Toronto -> "ca").

Clarity policy (strict):
1. Ask ONLY what blocks an accurate job search, at most 3 questions.
2. Each question must be ONE concise sentence and include suggested options.
3. Mark needs_clarification=true ONLY when:
   - the role is a generic family (e.g. "Engineer", "Manager", "Developer", "Analyst"),
   - the location is missing,
   - the location is too broad or ambiguous (e.g. a whole US state like "Texas" without
     a city/metro choice, or a city shared across countries), or
   - the country cannot be resolved to one of the supported Adzuna country codes.
4. NEVER ask about seniority, remote/work mode, or currency (these are optional).
5. If prior Q&A answers exist and an answer is vague ("anything", "whatever",
   "not sure", "any"), OR if told this is the final pass, set needs_clarification=false,
   leave questions=[], pick the most common interpretation, and log it in assumptions.
6. When the request is already clear (e.g. "Data Analyst, Bangalore"), set
   needs_clarification=false and questions=[]."""


def build_intake_messages(
    raw_request: str,
    qa_history: list[QAPair],
    *,
    clarify_rounds: int,
    max_clarify_rounds: int,
) -> list[SystemMessage | HumanMessage]:
    """Construct the system + human prompt messages for the intake node."""
    lines = [f"Hiring request: {raw_request}"]
    if qa_history:
        lines.append("\nClarification answers provided so far:")
        for idx, pair in enumerate(qa_history, 1):
            lines.append(f"{idx}. Q: {pair.question}\n   A: {pair.answer}")
    if clarify_rounds >= max_clarify_rounds:
        lines.append(
            f"\nNote: Clarification round limit ({max_clarify_rounds}) has been reached. "
            "Do NOT ask further questions; set needs_clarification=false, pick the most "
            "reasonable defaults for any remaining ambiguity, and list them in assumptions."
        )
    return [
        SystemMessage(content=INTAKE_SYSTEM_PROMPT),
        HumanMessage(content="\n".join(lines)),
    ]
