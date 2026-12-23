"""
Content Engine V1 — Research Orchestrator & Adapters

Provides modular research collectors (HN, Reddit, ArXiv, Agent Reach)
and a unified fault-tolerant ResearchOrchestrator.
"""

from __future__ import annotations

import asyncio
import logging

from src.research.agent_reach import fetch_agent_reach_trends
from src.research.arxiv import fetch_arxiv_trends
from src.research.blogs_rss import fetch_blogs_trends
from src.research.crawler import enrich_top_trends, fetch_article_text
from src.research.hf_papers import fetch_hf_papers
from src.research.hn import fetch_hn_trends
from src.research.reddit import fetch_reddit_trends
from src.schemas.models import TrendBrief
from src.storage.db import trend_brief_exists, upsert_trend_brief

logger = logging.getLogger(__name__)


def compute_engagement_score(brief: TrendBrief) -> float:
    """Compute a heuristic engagement/relevance score for ranking."""
    signals = brief.engagement_signals or {}
    points = float(signals.get("points", 0))
    upvotes = float(signals.get("upvotes", 0))
    comments = float(signals.get("comments", 0))

    base_score = points + upvotes + (2.0 * comments)
    if brief.source_platform == "arxiv":
        # Academic papers lack upvotes; give a competitive baseline
        base_score += 25.0

    return base_score


class ResearchOrchestrator:
    """
    Coordinates multi-source trend ingestion, fault tolerance,
    in-batch and SQLite deduplication, scoring/ranking, and crawler enrichment.
    """

    def __init__(
        self,
        max_candidates: int = 10,
        top_enrich: int = 3,
        crawler_timeout: float = 10.0,
    ) -> None:
        self.max_candidates = max_candidates
        self.top_enrich = top_enrich
        self.crawler_timeout = crawler_timeout

    async def gather(
        self,
        dedup_against_db: bool = True,
        save_to_db: bool = True,
        include_reddit: bool = False,
        errors: list[str] | None = None,
    ) -> list[TrendBrief]:
        """
        Fetch from all sources in parallel with fault tolerance.
        Reddit is disabled by default to avoid 403/429 blocks in favor of high-signal sources.
        Returns top enriched, validated TrendBrief objects.
        """
        tasks = [
            fetch_hn_trends(errors=errors),
            fetch_hf_papers(errors=errors),
            fetch_blogs_trends(errors=errors),
            fetch_arxiv_trends(errors=errors),
            fetch_agent_reach_trends(),
        ]
        sources = [
            "Hacker News",
            "HF Papers",
            "Engineering Blogs",
            "ArXiv",
            "Agent Reach",
        ]

        if include_reddit:
            tasks.append(fetch_reddit_trends())
            sources.append("Reddit")

        results = await asyncio.gather(*tasks, return_exceptions=True)
        raw_briefs: list[TrendBrief] = []

        for src_name, result in zip(sources, results, strict=False):
            if isinstance(result, Exception):
                logger.warning("Research source %s failed: %s", src_name, result)
                if errors is not None:
                    errors.append(f"{src_name}: {type(result).__name__}: {result}")
            elif isinstance(result, list):
                raw_briefs.extend(result)
            else:
                logger.warning(
                    "Research source %s returned unexpected type: %s",
                    src_name,
                    type(result),
                )

        # In-batch deduplication by content_hash
        seen_hashes: set[str] = set()
        deduped_briefs: list[TrendBrief] = []
        for brief in raw_briefs:
            if brief.content_hash in seen_hashes:
                continue
            seen_hashes.add(brief.content_hash)

            # SQLite deduplication
            if dedup_against_db and trend_brief_exists(brief.content_hash):
                continue

            deduped_briefs.append(brief)

        # Sort by engagement / relevance score descending
        deduped_briefs.sort(key=compute_engagement_score, reverse=True)

        # Retain top candidates
        candidates = deduped_briefs[: self.max_candidates]

        # Enrich top N candidates via crawler
        enriched = await enrich_top_trends(
            candidates,
            top_n=self.top_enrich,
            timeout=self.crawler_timeout,
            errors=errors,
        )

        # Persist to database if requested
        if save_to_db:
            for brief in enriched:
                upsert_trend_brief(brief)

        return enriched


async def gather_live_trends(
    max_candidates: int = 10,
    top_enrich: int = 3,
    dedup_against_db: bool = True,
    save_to_db: bool = True,
    include_reddit: bool = False,
    errors: list[str] | None = None,
) -> list[TrendBrief]:
    """Convenience wrapper for ResearchOrchestrator.gather."""
    orchestrator = ResearchOrchestrator(
        max_candidates=max_candidates,
        top_enrich=top_enrich,
    )
    return await orchestrator.gather(
        dedup_against_db=dedup_against_db,
        save_to_db=save_to_db,
        include_reddit=include_reddit,
        errors=errors,
    )


__all__ = [
    "ResearchOrchestrator",
    "compute_engagement_score",
    "enrich_top_trends",
    "fetch_agent_reach_trends",
    "fetch_article_text",
    "fetch_arxiv_trends",
    "fetch_blogs_trends",
    "fetch_hf_papers",
    "fetch_hn_trends",
    "fetch_reddit_trends",
    "gather_live_trends",
]
