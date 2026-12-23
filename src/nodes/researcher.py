"""
Content Engine V1 — Researcher Node

Ingests trends from fixture data (dry-run mode) or live keyless sources
(HN Algolia, Reddit JSON, ArXiv Atom, Agent Reach CLI, Crawl4AI/BeautifulSoup).
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import re
from datetime import datetime

from src.research import gather_live_trends
from src.schemas.models import EngineState, TrendBrief
from src.storage.db import init_db, trend_brief_exists, upsert_trend_brief

logger = logging.getLogger(__name__)

# AI/ML topic keywords — word-boundary matched to filter out non-tech/finance stories
_AI_ML_KEYWORDS = [
    "ai",
    "llm",
    "agent",
    "model",
    "ml",
    "rag",
    "transformer",
    "inference",
    "openai",
    "anthropic",
    "gemini",
    "llama",
    "qwen",
    "pytorch",
    "gpu",
    "langgraph",
    "autogen",
    "crewai",
    "nemotron",
    "groq",
]
_AI_ML_PATTERN = re.compile(
    r"\b(?:" + "|".join(re.escape(kw) for kw in _AI_ML_KEYWORDS) + r")s?\b",
    re.IGNORECASE,
)


def _is_ai_ml_related(title: str, summary: str) -> bool:
    """Return True if the trend brief appears to be AI/ML related."""
    return bool(_AI_ML_PATTERN.search(f"{title} {summary}"))


# Fixture data for dry-run mode
FIXTURE_TRENDS = [
    {
        "title": "LangGraph v0.2: Stateful Multi-Agent Orchestration",
        "summary": "LangGraph introduces StateGraph for deterministic workflow orchestration with built-in persistence, human-in-the-loop, and streaming. Key features: conditional edges, retry policies, and checkpointing.",
        "source_url": "https://langchain-ai.github.io/langgraph/concepts/",
        "source_platform": "blog",
        "author": "LangChain Team",
        "published_at": "2026-01-10T14:00:00Z",
        "engagement_signals": {"views": 5000, "likes": 800, "shares": 150},
    },
    {
        "title": "AutoGen 0.4: Conversational Agents with GroupChat",
        "summary": "Microsoft AutoGen 0.4 adds nested chats, improved GroupChat manager, and better tool integration. Demonstrates multi-agent coding workflows with GPT-4.",
        "source_url": "https://microsoft.github.io/autogen/docs/overview",
        "source_platform": "blog",
        "author": "Microsoft Research",
        "published_at": "2026-01-12T09:30:00Z",
        "engagement_signals": {"views": 3200, "likes": 450, "comments": 89},
    },
    {
        "title": "CrewAI: Role-Based Agent Crews for Business Automation",
        "summary": "CrewAI simplifies multi-agent systems with role-based crews (Researcher, Writer, Reviewer) and process-driven execution. Good for content pipelines and research tasks.",
        "source_url": "https://docs.crewai.com/",
        "source_platform": "blog",
        "author": "CrewAI Team",
        "published_at": "2026-01-14T16:45:00Z",
        "engagement_signals": {"views": 2800, "likes": 320, "shares": 67},
    },
    {
        "title": "Nemotron 3 Ultra: NVIDIA's New Reasoning Model",
        "summary": "NVIDIA releases Nemotron-3-Ultra (550B params) with strong reasoning capabilities. Available via NVIDIA NIM and OpenRouter. Benchmarks show competitive performance on MMLU and coding tasks.",
        "source_url": "https://developer.nvidia.com/nemotron-3-ultra",
        "source_platform": "blog",
        "author": "NVIDIA",
        "published_at": "2026-01-13T11:00:00Z",
        "engagement_signals": {"views": 4100, "likes": 600, "comments": 120},
    },
    {
        "title": "Groq LPU Inference: 1000+ Tokens/sec on Llama-3",
        "summary": "Groq demonstrates LPU (Language Processing Unit) achieving 1000+ tokens/sec on Llama-3-70B. New GroqCloud API offers generous free tier for developers.",
        "source_url": "https://groq.com/lpu-inference/",
        "source_platform": "blog",
        "author": "Groq Team",
        "published_at": "2026-01-11T13:20:00Z",
        "engagement_signals": {"views": 6500, "likes": 1200, "shares": 300},
    },
]


async def researcher_node(state: EngineState) -> EngineState:
    """
    Researcher node: ingest trends from multiple sources, deduplicate, store in SQLite.
    In dry-run mode, returns FIXTURE_TRENDS with zero network calls.
    In live mode, uses ResearchOrchestrator (gather_live_trends).
    """
    dry_run = "DRY_RUN" in (state.errors or [])

    if dry_run:
        new_briefs: list[TrendBrief] = []
        for trend in FIXTURE_TRENDS:
            if not _is_ai_ml_related(trend["title"], trend["summary"]):
                continue

            brief = TrendBrief.create(
                title=trend["title"],
                summary=trend["summary"],
                source_url=trend["source_url"],
                source_platform=trend["source_platform"],
                author=trend.get("author"),
                published_at=datetime.fromisoformat(trend["published_at"])
                if trend.get("published_at")
                else None,
                engagement_signals=trend.get("engagement_signals", {}),
            )

            # Skip deduplication filtering in dry-run so repeated dry runs stay deterministic
            if dry_run or not trend_brief_exists(brief.content_hash):
                upsert_trend_brief(brief)
                new_briefs.append(brief)

        state.trend_briefs = new_briefs
    else:
        live_briefs = await gather_live_trends(
            max_candidates=10,
            top_enrich=3,
            dedup_against_db=True,
            save_to_db=True,
            include_reddit=False,  # Disabled by default to avoid 403/429
            errors=state.source_errors,
        )
        state.trend_briefs = [
            b for b in live_briefs if _is_ai_ml_related(b.title, b.summary)
        ]

    state.current_node = "supervisor"
    return state


# CLI for standalone testing
if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Content Engine V1 Researcher Node")
    parser.add_argument(
        "--live",
        action="store_true",
        help="Run live trend collection across HN, Reddit, ArXiv, and Agent Reach",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Run with offline fixture trends (default when --live is not passed)",
    )
    args = parser.parse_args()

    async def main() -> None:
        init_db()
        state = EngineState() if args.live else EngineState(errors=["DRY_RUN"])
        result = await researcher_node(state)
        mode_label = "live" if args.live else "dry-run"
        print(f"Collected {len(result.trend_briefs)} trend briefs ({mode_label})")
        for brief in result.trend_briefs:
            print(
                f"  - [{brief.source_platform}] {brief.title} ({brief.content_hash[:8]})"
            )

    asyncio.run(main())
