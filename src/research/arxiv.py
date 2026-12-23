"""
ArXiv Research Adapter

Queries keyless ArXiv Atom API and parses entries with feedparser.
"""

from __future__ import annotations

import asyncio
import calendar
import logging
from datetime import UTC, datetime

import feedparser
import httpx

from src.schemas.models import TrendBrief

logger = logging.getLogger(__name__)

ARXIV_API_URL = "http://export.arxiv.org/api/query"
DEFAULT_SEARCH_QUERY = "cat:cs.AI OR cat:cs.CL OR cat:cs.LG"
DEFAULT_MAX_RESULTS = 15
DEFAULT_TIMEOUT = 15.0
RATE_LIMIT_SECONDS = 3.0


async def fetch_arxiv_trends(
    search_queries: list[str] | None = None,
    max_results: int = DEFAULT_MAX_RESULTS,
    rate_limit_delay: float = RATE_LIMIT_SECONDS,
    client: httpx.AsyncClient | None = None,
    errors: list[str] | None = None,
) -> list[TrendBrief]:
    """
    Query the ArXiv Atom API for recent AI/CL/LG preprints.
    Respects ArXiv's 1 request / 3 seconds rate-limit guideline across multiple calls.
    """
    queries = search_queries or [DEFAULT_SEARCH_QUERY]
    briefs: list[TrendBrief] = []

    should_close_client = False
    if client is None:
        client = httpx.AsyncClient(timeout=DEFAULT_TIMEOUT, follow_redirects=True)
        should_close_client = True

    try:
        for idx, query in enumerate(queries):
            if idx > 0 and rate_limit_delay > 0:
                await asyncio.sleep(rate_limit_delay)

            params = {
                "search_query": query,
                "sortBy": "submittedDate",
                "sortOrder": "descending",
                "max_results": max_results,
            }

            try:
                response = await client.get(ARXIV_API_URL, params=params)
                if response.status_code != 200:
                    logger.warning(
                        "ArXiv API returned status %s for query '%s'",
                        response.status_code,
                        query,
                    )
                    continue

                feed = feedparser.parse(response.text)
                for entry in feed.get("entries", []):
                    title = " ".join((entry.get("title") or "").split())
                    if not title:
                        continue

                    raw_summary = " ".join((entry.get("summary") or "").split())
                    summary = (raw_summary or title)[:4000]

                    source_url = (entry.get("link") or entry.get("id") or "").strip()
                    if not source_url.startswith(("http://", "https://")):
                        continue

                    authors = entry.get("authors", [])
                    author_names = [
                        a.get("name", "").strip() for a in authors if a.get("name")
                    ]
                    author_str = (
                        ", ".join(author_names)[:200]
                        if author_names
                        else "arXiv Authors"
                    )

                    published_at = None
                    published_parsed = entry.get("published_parsed")
                    if published_parsed:
                        timestamp = calendar.timegm(published_parsed)
                        published_at = datetime.fromtimestamp(timestamp, tz=UTC)

                    brief = TrendBrief.create(
                        title=title[:500],
                        summary=summary,
                        source_url=source_url,
                        source_platform="arxiv",
                        author=author_str,
                        published_at=published_at,
                        engagement_signals={},
                    )
                    briefs.append(brief)

            except (httpx.RequestError, httpx.TimeoutException) as exc:
                logger.warning("ArXiv request failed for query '%s': %s", query, exc)
                if errors is not None:
                    errors.append(f"arxiv: {type(exc).__name__}: {exc}")
                continue
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    "Unexpected error fetching ArXiv query '%s': %s", query, exc
                )
                if errors is not None:
                    errors.append(f"arxiv: {type(exc).__name__}: {exc}")
                continue
    finally:
        if should_close_client:
            await client.aclose()

    return briefs
