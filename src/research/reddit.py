"""
Reddit Research Adapter

Queries keyless Reddit RSS feeds across AI/ML subreddits.
RSS (https://www.reddit.com/r/{sub}/.rss) bypasses most 403 blocks cleanly.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime

import feedparser
import httpx

from src.schemas.models import TrendBrief

logger = logging.getLogger(__name__)

DEFAULT_SUBREDDITS = ["LocalLLaMA", "MachineLearning", "LangChain"]
DEFAULT_LIMIT = 15
DEFAULT_TIMEOUT = 10.0
USER_AGENT = "ContentEngineV1/1.0 (by /u/content_engine_bot)"
# Polite delay between subreddit requests to avoid 429
SUBREDDIT_DELAY_SECONDS = 1.5


async def fetch_reddit_trends(
    subreddits: list[str] | None = None,
    limit: int = DEFAULT_LIMIT,
    client: httpx.AsyncClient | None = None,
) -> list[TrendBrief]:
    """
    Fetch hot posts from AI/ML subreddits via Reddit's keyless RSS feeds.
    Uses feedparser to parse RSS (bypasses most 403/429 blocks).
    Falls back gracefully on HTTP errors.
    """
    target_subs = subreddits or DEFAULT_SUBREDDITS
    briefs: list[TrendBrief] = []
    headers = {"User-Agent": USER_AGENT}

    should_close_client = False
    if client is None:
        client = httpx.AsyncClient(
            timeout=DEFAULT_TIMEOUT, headers=headers, follow_redirects=True
        )
        should_close_client = True

    try:
        for i, sub in enumerate(target_subs):
            # Polite delay between subreddit requests to avoid 429
            if i > 0:
                await asyncio.sleep(SUBREDDIT_DELAY_SECONDS)

            # Use RSS feed instead of .json endpoint to avoid 403 blocks
            # Base RSS feed (not hot/.rss which 404s on some subreddits)
            url = f"https://www.reddit.com/r/{sub}/.rss?limit={limit}"
            try:
                response = await client.get(url, headers=headers)
                if response.status_code in (403, 429):
                    logger.warning(
                        "Reddit RSS rate-limited or blocked r/%s (HTTP %s)",
                        sub,
                        response.status_code,
                    )
                    continue
                if response.status_code != 200:
                    logger.warning(
                        "Reddit RSS returned status %s for r/%s",
                        response.status_code,
                        sub,
                    )
                    continue

                # Parse RSS with feedparser
                feed = feedparser.parse(response.text)
                for entry in feed.entries[:limit]:
                    title = (entry.get("title") or "").strip()
                    if not title:
                        continue

                    # Skip stickied/moderator posts (RSS may not have this info, but we try)
                    # Reddit RSS doesn't expose stickied flag reliably; filter by title patterns
                    title_lower = title.lower()
                    if any(
                        title_lower.startswith(prefix)
                        for prefix in [
                            "[stickied]",
                            "[announcement]",
                            "weekly",
                            "daily",
                            "stickied",
                            "announcement",
                            "pinned",
                        ]
                    ):
                        continue

                    summary = (
                        entry.get("summary")
                        or entry.get("description")
                        or f"{title} (Reddit r/{sub} discussion)"
                    )[:4000]
                    # Clean HTML from summary if present
                    import re

                    summary = re.sub(r"<[^>]+>", "", summary).strip()

                    link = (
                        entry.get("link")
                        or entry.get("id")
                        or f"https://www.reddit.com/r/{sub}"
                    )
                    # Ensure link is absolute
                    if not link.startswith(("http://", "https://")):
                        link = f"https://www.reddit.com{link}"

                    author = entry.get("author") or "redditor"

                    # Parse published date
                    published_at = None
                    if entry.get("published_parsed"):
                        from time import mktime

                        published_at = datetime.fromtimestamp(
                            mktime(entry.published_parsed), tz=UTC
                        )
                    elif entry.get("updated_parsed"):
                        from time import mktime

                        published_at = datetime.fromtimestamp(
                            mktime(entry.updated_parsed), tz=UTC
                        )

                    # Engagement signals not available in RSS, default to 0
                    upvotes = 0
                    num_comments = 0

                    brief = TrendBrief.create(
                        title=title[:500],
                        summary=summary,
                        source_url=link,
                        source_platform="reddit",
                        author=str(author)[:200],
                        published_at=published_at,
                        engagement_signals={
                            "upvotes": upvotes,
                            "comments": num_comments,
                        },
                    )
                    briefs.append(brief)

            except (httpx.RequestError, httpx.TimeoutException) as exc:
                logger.warning("Reddit RSS request failed for r/%s: %s", sub, exc)
                continue
            except Exception as exc:  # noqa: BLE001
                logger.warning("Unexpected error fetching RSS for r/%s: %s", sub, exc)
                continue
    finally:
        if should_close_client:
            await client.aclose()

    return briefs
