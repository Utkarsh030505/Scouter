"""LangGraph StateGraph assembly with injected collaborators and MemorySaver."""
from __future__ import annotations

from dataclasses import dataclass
from functools import partial
from typing import Any

from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph

from scout.agent.nodes.clarify import clarify
from scout.agent.nodes.intake import make_intake_node
from scout.agent.nodes.plan_search import plan_search
from scout.agent.nodes.report_request import report_request
from scout.agent.routing import route_after_intake
from scout.agent.state import ScoutState
from scout.config import Settings
from scout.infra.jobs.base import JobsProvider


@dataclass
class GraphDeps:
    """Explicit collaborator bundle injected into build_graph (no globals)."""

    settings: Settings
    llm_gateway: Any
    jobs_provider: JobsProvider | None = None


def build_graph(
    deps: GraphDeps,
    *,
    checkpointer: MemorySaver | None = None,
):
    """Build and compile the Talent Market Scout StateGraph."""
    builder = StateGraph(ScoutState)

    builder.add_node("intake", make_intake_node(deps.llm_gateway, deps.settings))
    builder.add_node("clarify", clarify)
    builder.add_node("plan_search", plan_search)
    builder.add_node("report_request", report_request)

    builder.add_edge(START, "intake")
    builder.add_conditional_edges(
        "intake",
        partial(route_after_intake, max_clarify_rounds=deps.settings.max_clarify_rounds),
        {
            "clarify": "clarify",
            "plan_search": "plan_search",
        },
    )
    builder.add_edge("clarify", "intake")
    builder.add_edge("plan_search", "report_request")
    builder.add_edge("report_request", END)

    return builder.compile(checkpointer=checkpointer or MemorySaver())
