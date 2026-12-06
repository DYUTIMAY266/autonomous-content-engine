"""
Content Engine V1 — LangGraph Workflow

Compiled StateGraph: researcher → supervisor → creator → critic
(conditional retry loop back to creator, max 2 retries) → publisher → verifier.

CLI entrypoint: uv run python -m src.graph.workflow --dry-run
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from typing import Literal

from langgraph.graph import END, StateGraph

from src.nodes.creator import creator_node
from src.nodes.critic import critic_node
from src.nodes.publisher import publisher_node
from src.nodes.researcher import researcher_node
from src.nodes.supervisor import supervisor_node
from src.nodes.verifier import verifier_node
from src.schemas.models import EngineState
from src.storage.db import init_db

# Node name constants
RESEARCHER = "researcher"
SUPERVISOR = "supervisor"
CREATOR = "creator"
CRITIC = "critic"
PUBLISHER = "publisher"
VERIFIER = "verifier"


def should_retry_creator(state: EngineState) -> Literal["creator", "publisher"]:
    """
    Conditional edge: if critique failed and retries < 2, loop back to creator.
    If critique failed and retries >= 2, route to END (FAILED_CRITIQUE) instead of publisher.
    Never publish drafts that failed critique.
    """
    if state.critique_result is None:
        return PUBLISHER

    if state.critique_result.should_retry:
        return CREATOR

    # Critique failed but we've exhausted retries — never publish failed drafts
    if state.retry_count >= 2:
        return "FAILED_CRITIQUE"

    return PUBLISHER


def has_errors(state: EngineState) -> Literal["ERROR", "CONTINUE"]:
    """Check for fatal errors."""
    if state.errors and any("ERROR" in e.upper() for e in state.errors):
        return "ERROR"
    return "CONTINUE"


def build_workflow() -> StateGraph:
    """
    Build and compile the LangGraph StateGraph.
    """
    workflow = StateGraph(EngineState)

    # Add nodes
    workflow.add_node(RESEARCHER, researcher_node)
    workflow.add_node(SUPERVISOR, supervisor_node)
    workflow.add_node(CREATOR, creator_node)
    workflow.add_node(CRITIC, critic_node)
    workflow.add_node(PUBLISHER, publisher_node)
    workflow.add_node(VERIFIER, verifier_node)

    # Define edges
    workflow.set_entry_point(RESEARCHER)

    workflow.add_edge(RESEARCHER, SUPERVISOR)
    workflow.add_edge(SUPERVISOR, CREATOR)
    workflow.add_edge(CREATOR, CRITIC)

    # Conditional edge: critic -> creator (retry) OR publisher OR FAILED_CRITIQUE
    workflow.add_conditional_edges(
        CRITIC,
        should_retry_creator,
        {
            CREATOR: CREATOR,
            PUBLISHER: PUBLISHER,
            "FAILED_CRITIQUE": END,
        },
    )

    workflow.add_edge(PUBLISHER, VERIFIER)
    workflow.add_edge(VERIFIER, END)

    # Error handling
    workflow.add_conditional_edges(
        RESEARCHER,
        has_errors,
        {"ERROR": END, "CONTINUE": SUPERVISOR},
    )
    workflow.add_conditional_edges(
        SUPERVISOR,
        has_errors,
        {"ERROR": END, "CONTINUE": CREATOR},
    )
    workflow.add_conditional_edges(
        CREATOR,
        has_errors,
        {"ERROR": END, "CONTINUE": CRITIC},
    )
    workflow.add_conditional_edges(
        PUBLISHER,
        has_errors,
        {"ERROR": END, "CONTINUE": VERIFIER},
    )
    workflow.add_conditional_edges(
        VERIFIER,
        has_errors,
        {"ERROR": END, "CONTINUE": END},
    )

    return workflow.compile()


# Compiled workflow instance
app = build_workflow()


async def run_workflow(dry_run: bool = True) -> EngineState:
    """
    Execute the complete workflow.
    """
    init_db()

    initial_state = EngineState(dry_run=dry_run)
    if dry_run:
        initial_state.errors = [
            "DRY_RUN"
        ]  # Signal to nodes to use mocks (legacy compat)

    print(f"[START] Content Engine V1 workflow (dry_run={dry_run})")
    print(f"   Run ID: {initial_state.run_id}")

    final_state_dict = await app.ainvoke(initial_state)
    final_state = EngineState.from_checkpoint(final_state_dict)

    # Print summary
    print("\n[COMPLETE] Workflow Complete")
    print(f"   Final Node: {final_state.current_node}")
    print(f"   Trends Researched: {len(final_state.trend_briefs)}")
    print(
        f"   Content Plan: {final_state.content_plan.trend_brief.title if final_state.content_plan else 'None'}"
    )
    print(f"   Drafts Generated: {len(final_state.draft_assets)}")
    print(
        f"   Critique Passed: {final_state.critique_result.passed if final_state.critique_result else 'N/A'}"
    )
    print(f"   Retry Count: {final_state.retry_count}")
    print(f"   Published: {len(final_state.publish_receipts)}")
    print(f"   Verified: {len(final_state.verification_reports)}")

    if final_state.errors:
        print(f"   Errors: {final_state.errors}")

    return final_state


def main() -> int:
    """CLI entrypoint."""
    parser = argparse.ArgumentParser(description="Content Engine V1 Workflow")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        default=True,
        help="Run in dry-run mode (mock LLM calls, no external API)",
    )
    parser.add_argument(
        "--live",
        action="store_true",
        help="Run live (requires LiteLLM proxy running, API keys configured)",
    )
    args = parser.parse_args()

    dry_run = not args.live

    try:
        final_state = asyncio.run(run_workflow(dry_run=dry_run))

        # Exit code based on success
        if final_state.current_node == "COMPLETED" and final_state.verification_reports:
            all_verified = all(r.verified for r in final_state.verification_reports)
            return 0 if all_verified else 1
        elif final_state.errors and any(
            "ERROR" in e.upper() for e in final_state.errors
        ):
            return 1
        else:
            return 0

    except KeyboardInterrupt:
        print("\n[INTERRUPTED] Interrupted by user")
        return 130
    except Exception as e:  # noqa: BLE001
        print(f"\n[FAILED] Workflow failed: {e}")
        import traceback

        traceback.print_exc()
        return 1


if __name__ == "__main__":
    sys.exit(main())
