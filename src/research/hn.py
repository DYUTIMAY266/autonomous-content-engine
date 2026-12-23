"""
Hacker News Research Adapter

Queries keyless Algolia HN Search API for recent AI/ML stories.
Drops non-AI/ML topics (e.g., finance/billionaire) before ranking.
"""

from __future__ import annotations

import logging
import re
import time
from datetime import UTC, datetime
from typing import Any

import httpx

from src.schemas.models import TrendBrief

logger = logging.getLogger(__name__)

HN_SEARCH_URL = "https://hn.algolia.com/api/v1/search_by_date"
DEFAULT_QUERIES = [
    "LLM",
    "AI agent",
    "LangGraph",
    "open source AI",
    # Extended AI/ML keyword list — off-topic (billionaire/finance) stories dropped here
    "RAG",
    "transformer",
    "inference",
    "OpenAI",
    "Anthropic",
    "Gemini",
    "Llama",
    "Qwen",
    "PyTorch",
    "GPU",
]
DEFAULT_WINDOW_HOURS = 72
DEFAULT_TIMEOUT = 10.0


_AI_ML_PATTERN = re.compile(
    r"\b(?:llm|agent|model|ml|rag|transformer|inference|openai|anthropic|gemini|llama|qwen|pytorch|gpu|ai|langgraph)s?\b",
    re.IGNORECASE,
)


def _is_ai_ml_story(title: str, summary: str) -> bool:
    """Return True if the story is about AI/ML (not finance/billionaire etc.)."""
    return bool(_AI_ML_PATTERN.search(f"{title} {summary}"))


async def fetch_hn_trends(
    queries: list[str] | None = None,
    window_hours: int = DEFAULT_WINDOW_HOURS,
    limit_per_query: int = 10,
    client: httpx.AsyncClient | None = None,
    errors: list[str] | None = None,
) -> list[TrendBrief]:
    """
    Query the HN Algolia API for recent AI/ML stories.
    Drops non-AI/ML topics (e.g., finance/billionaire) before ranking.
    Returns normalized TrendBrief objects.
    """
    search_queries = queries or DEFAULT_QUERIES
    cutoff_timestamp = int(time.time()) - (window_hours * 3600)
    seen_ids: set[str] = set()
    briefs: list[TrendBrief] = []

    should_close_client = False
    if client is None:
        client = httpx.AsyncClient(timeout=DEFAULT_TIMEOUT)
        should_close_client = True

    try:
        for query in search_queries:
            params: dict[str, Any] = {
                "query": query,
                "tags": "story",
                "numericFilters": f"created_at_i>{cutoff_timestamp}",
                "hitsPerPage": limit_per_query,
            }
            try:
                response = await client.get(HN_SEARCH_URL, params=params)
                if response.status_code != 200:
                    logger.warning(
                        "HN Algolia API returned status %s for query '%s'",
                        response.status_code,
                        query,
                    )
                    continue

                data = response.json()
                hits = data.get("hits", [])
                for hit in hits:
                    object_id = str(hit.get("objectID") or "")
                    if not object_id or object_id in seen_ids:
                        continue
                    seen_ids.add(object_id)

                    title = (hit.get("title") or "").strip()
                    if not title:
                        continue

                    url = (hit.get("url") or "").strip()
                    hn_permalink = f"https://news.ycombinator.com/item?id={object_id}"
                    source_url = (
                        url if url.startswith(("http://", "https://")) else hn_permalink
                    )

                    story_text = hit.get("story_text") or ""
                    summary = (
                        story_text.strip() or f"{title} (Hacker News discussion)"
                    )[:4000]

                    author = hit.get("author") or "HN Community"
                    points = int(hit.get("points") or 0)
                    num_comments = int(hit.get("num_comments") or 0)

                    created_at_i = hit.get("created_at_i")
                    published_at = (
                        datetime.fromtimestamp(created_at_i, tz=UTC)
                        if created_at_i
                        else None
                    )

                    brief = TrendBrief.create(
                        title=title[:500],
                        summary=summary,
                        source_url=source_url,
                        source_platform="hackernews",
                        author=str(author)[:200],
                        published_at=published_at,
                        engagement_signals={"points": points, "comments": num_comments},
                    )
                    # Drop non-AI/ML stories (e.g., finance/billionaire posts)
                    if not _is_ai_ml_story(title, summary):
                        continue

                    briefs.append(brief)

            except (httpx.RequestError, httpx.TimeoutException) as exc:
                logger.warning(
                    "HN Algolia request failed for query '%s': %s", query, exc
                )
                if errors is not None:
                    errors.append(f"hackernews: {type(exc).__name__}: {exc}")
                continue
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    "Unexpected error querying HN Algolia for '%s': %s", query, exc
                )
                if errors is not None:
                    errors.append(f"hackernews: {type(exc).__name__}: {exc}")
                continue
    finally:
        if should_close_client:
            await client.aclose()

    return briefs
