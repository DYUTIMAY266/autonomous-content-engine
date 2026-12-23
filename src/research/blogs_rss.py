"""
AI Engineering Blogs Research Adapter

Uses feedparser to ingest primary-source architecture posts and releases
from top AI labs and engineering leaders (OpenAI, Anthropic, DeepMind,
Hugging Face, LangChain, Simon Willison).
"""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime
from time import mktime

import feedparser
import httpx

from src.schemas.models import TrendBrief

logger = logging.getLogger(__name__)

# Primary source RSS/Atom feeds for AI engineering
DEFAULT_BLOG_FEEDS = [
    {
        "name": "Hugging Face Blog",
        "url": "https://huggingface.co/blog/feed.xml",
        "author": "Hugging Face",
    },
    {
        "name": "LangChain Blog",
        "url": "https://blog.langchain.dev/rss/",
        "author": "LangChain",
    },
    {
        "name": "Simon Willison's Weblog",
        "url": "https://simonwillison.net/atom/everything/",
        "author": "Simon Willison",
    },
    {
        "name": "OpenAI News",
        "url": "https://openai.com/news/rss.xml",
        "author": "OpenAI",
    },
]

DEFAULT_TIMEOUT = 12.0
USER_AGENT = "ContentEngineV1/1.0 (AI Research Ingestion)"


def _parse_published_date(entry: feedparser.FeedParserDict) -> datetime | None:
    """Extract published/updated datetime from feed entry."""
    parsed_time = entry.get("published_parsed") or entry.get("updated_parsed")
    if parsed_time:
        try:
            return datetime.fromtimestamp(mktime(parsed_time), tz=UTC)
        except (ValueError, OverflowError):
            pass
    return None


async def fetch_blog_feed(
    feed_meta: dict[str, str],
    client: httpx.AsyncClient,
    limit: int = 5,
    errors: list[str] | None = None,
) -> list[TrendBrief]:
    """Fetch entries from a single blog RSS/Atom feed."""
    briefs: list[TrendBrief] = []
    feed_url = feed_meta["url"]
    author_default = feed_meta.get("author", "AI Blog")

    try:
        response = await client.get(feed_url, headers={"User-Agent": USER_AGENT})
        if response.status_code != 200:
            logger.warning("Feed %s returned status %s", feed_url, response.status_code)
            return briefs

        parsed = feedparser.parse(response.text)
        entries = parsed.entries[:limit]

        for entry in entries:
            title = entry.get("title", "").strip()
            if not title:
                continue

            link = entry.get("link", "").strip()
            if not link.startswith(("http://", "https://")):
                continue

            summary = entry.get("summary") or entry.get("description") or ""
            # Strip simple HTML tags from summary
            import re

            summary_clean = re.sub(r"<[^>]+>", " ", summary).strip()
            summary_clean = " ".join(summary_clean.split())[:3000]

            published_at = _parse_published_date(entry)
            author = entry.get("author") or author_default

            brief = TrendBrief.create(
                title=title,
                summary=summary_clean or f"{title} — {feed_meta['name']}",
                source_url=link,
                source_platform="blog",
                author=author,
                published_at=published_at,
                engagement_signals={"points": 50, "upvotes": 20, "comments": 10},
            )
            briefs.append(brief)

    except Exception as e:  # noqa: BLE001
        logger.warning("Failed to fetch/parse blog feed %s: %s", feed_url, e)
        if errors is not None:
            errors.append(f"blog: {type(e).__name__}: {e}")

    return briefs


async def fetch_blogs_trends(
    feeds: list[dict[str, str]] | None = None,
    limit_per_feed: int = 5,
    client: httpx.AsyncClient | None = None,
    errors: list[str] | None = None,
) -> list[TrendBrief]:
    """
    Fetch trending posts across top AI/ML engineering blogs.
    Fault-tolerant across multiple feeds.
    """
    target_feeds = feeds or DEFAULT_BLOG_FEEDS
    briefs: list[TrendBrief] = []
    should_close_client = False

    if client is None:
        client = httpx.AsyncClient(timeout=DEFAULT_TIMEOUT, follow_redirects=True)
        should_close_client = True

    try:
        tasks = [
            fetch_blog_feed(f, client, limit=limit_per_feed, errors=errors)
            for f in target_feeds
        ]
        results = await asyncio.gather(*tasks, return_exceptions=True)

        for feed_meta, res in zip(target_feeds, results, strict=False):
            if isinstance(res, Exception):
                logger.warning("Blog feed %s failed: %s", feed_meta["name"], res)
                if errors is not None:
                    errors.append(f"blog: {type(res).__name__}: {res}")
            elif isinstance(res, list):
                briefs.extend(res)

    finally:
        if should_close_client:
            await client.aclose()

    return briefs


if __name__ == "__main__":
    import asyncio

    async def main():
        briefs = await fetch_blogs_trends()
        for b in briefs:
            print(f"- [{b.author}] {b.title} ({b.source_url})")

    asyncio.run(main())
