"""LangGraph StateGraph assembly with injected collaborators and MemorySaver."""

from __future__ import annotations

from dataclasses import dataclass
from functools import partial
from typing import Any

from langgraph.checkpoint.memory import MemorySaver
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from langgraph.graph import END, START, StateGraph

from scout.agent.nodes.analyse_batch import make_analyse_batch_node
from scout.agent.nodes.assess import assess
from scout.agent.nodes.broaden import broaden
from scout.agent.nodes.clarify import clarify
from scout.agent.nodes.compute_stats import make_compute_stats_node
from scout.agent.nodes.execute_tool_calls import make_execute_tool_calls_node
from scout.agent.nodes.fetch_agent import make_fetch_agent_node
from scout.agent.nodes.insufficient import insufficient
from scout.agent.nodes.intake import make_intake_node
from scout.agent.nodes.plan_batches import make_plan_batches_node
from scout.agent.nodes.plan_search import make_plan_search_node
from scout.agent.nodes.review_plan import make_review_plan_node
from scout.agent.nodes.write_brief import make_write_brief_node
from scout.agent.routing import (
    route_after_assess,
    route_after_intake,
    route_after_plan,
    route_after_plan_review,
    route_batches,
)
from scout.agent.state import ScoutState
from scout.config import Settings
from scout.infra.jobs.base import JobsProvider
from scout.infra.jobs.cache import AdzunaCallBudget
from scout.infra.jobs.fixture import FixtureProvider


@dataclass
class GraphDeps:
    """Explicit collaborator bundle injected into build_graph (no globals)."""

    settings: Settings
    llm_gateway: Any
    jobs_provider: JobsProvider | None = None
    call_budget: AdzunaCallBudget | None = None


def make_checkpointer() -> MemorySaver:
    """Create a MemorySaver that explicitly registers domain Pydantic schema types."""
    serde = JsonPlusSerializer(
        allowed_msgpack_modules=[
            ("scout.domain.schemas", "BatchAnalysis"),
            ("scout.domain.schemas", "DemandStats"),
            ("scout.domain.schemas", "EmployerCount"),
            ("scout.domain.schemas", "EvidencePosting"),
            ("scout.domain.schemas", "HiringOutlook"),
            ("scout.domain.schemas", "HiringRequest"),
            ("scout.domain.schemas", "Insight"),
            ("scout.domain.schemas", "MarketBrief"),
            ("scout.domain.schemas", "MarketStats"),
            ("scout.domain.schemas", "PlanDecision"),
            ("scout.domain.schemas", "PlanEdit"),
            ("scout.domain.schemas", "Posting"),
            ("scout.domain.schemas", "PostingAnalysis"),
            ("scout.domain.schemas", "QAPair"),
            ("scout.domain.schemas", "Recommendations"),
            ("scout.domain.schemas", "RunNotes"),
            ("scout.domain.schemas", "SalaryBand"),
            ("scout.domain.schemas", "SalaryStats"),
            ("scout.domain.schemas", "SearchPlan"),
            ("scout.domain.schemas", "SkillCount"),
            ("scout.domain.schemas", "TitleCount"),
        ]
    )
    return MemorySaver(serde=serde)


def build_graph(
    deps: GraphDeps,
    *,
    checkpointer: MemorySaver | None = None,
):
    """Build and compile the Talent Market Scout StateGraph."""
    provider: JobsProvider = deps.jobs_provider or FixtureProvider(
        description_max_chars=deps.settings.description_max_chars
    )
    builder = StateGraph(ScoutState)

    builder.add_node("intake", make_intake_node(deps.llm_gateway, deps.settings))
    builder.add_node("clarify", clarify)
    builder.add_node("plan_search", make_plan_search_node(deps.llm_gateway, deps.settings))
    builder.add_node("review_plan", make_review_plan_node(deps.settings))
    builder.add_node(
        "fetch_agent",
        make_fetch_agent_node(deps.llm_gateway, provider, deps.settings),
    )
    builder.add_node(
        "execute_tool_calls",
        make_execute_tool_calls_node(provider, deps.settings, call_budget=deps.call_budget),
    )
    builder.add_node("assess", assess)
    builder.add_node("broaden", broaden)
    builder.add_node("plan_batches", make_plan_batches_node(deps.settings))
    builder.add_node("analyse_batch", make_analyse_batch_node(deps.llm_gateway, deps.settings))
    builder.add_node("compute_stats", make_compute_stats_node(deps.settings))
    builder.add_node("write_brief", make_write_brief_node(deps.llm_gateway, deps.settings))
    builder.add_node("insufficient", insufficient)

    builder.add_edge(START, "intake")
    builder.add_conditional_edges(
        "intake",
        partial(route_after_intake, max_clarify_rounds=deps.settings.max_clarify_rounds),
        {
            "clarify": "clarify",
            "plan_search": "plan_search",
            "insufficient": "insufficient",
        },
    )
    builder.add_edge("clarify", "intake")
    builder.add_conditional_edges(
        "plan_search",
        route_after_plan,
        {
            "review_plan": "review_plan",
            "fetch_agent": "fetch_agent",
        },
    )
    builder.add_conditional_edges(
        "review_plan",
        partial(
            route_after_plan_review, max_plan_review_rounds=deps.settings.max_plan_review_rounds
        ),
        {
            "review_plan": "review_plan",
            "fetch_agent": "fetch_agent",
            "end": END,
        },
    )
    builder.add_edge("fetch_agent", "execute_tool_calls")
    builder.add_edge("execute_tool_calls", "assess")
    builder.add_conditional_edges(
        "assess",
        partial(
            route_after_assess,
            min_relevant_postings=deps.settings.min_relevant_postings,
            min_postings_for_brief=deps.settings.min_postings_for_brief,
            max_fetch_attempts=deps.settings.max_fetch_attempts,
        ),
        {
            "plan_batches": "plan_batches",
            "broaden": "broaden",
            "insufficient": "insufficient",
        },
    )
    builder.add_edge("broaden", "fetch_agent")
    builder.add_conditional_edges(
        "plan_batches",
        route_batches,
        ["analyse_batch", "compute_stats"],
    )
    builder.add_edge("analyse_batch", "compute_stats")
    builder.add_edge("compute_stats", "write_brief")
    builder.add_edge("write_brief", END)
    builder.add_edge("insufficient", END)

    return builder.compile(checkpointer=checkpointer or make_checkpointer())
