"""
Article Crawler & Content Enrichment

Enriches top-ranked TrendBrief items with full article text.
Uses crawl4ai if installed; otherwise falls back to httpx.get + BeautifulSoup.
"""

from __future__ import annotations

import asyncio
import importlib
import logging
from typing import Any

import httpx
from bs4 import BeautifulSoup

from src.schemas.models import TrendBrief

logger = logging.getLogger(__name__)

DEFAULT_TIMEOUT = 10.0
DEFAULT_MAX_CHARS = 4000
USER_AGENT = "ContentEngineV1/1.0 (+https://github.com/content-engine-v1)"


def extract_clean_text_from_html(html: str, max_chars: int = DEFAULT_MAX_CHARS) -> str:
    """
    Strip non-content tags (<script>, <style>, <nav>, <footer>) and extract clean text.
    """
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(["script", "style", "nav", "footer"]):
        tag.decompose()

    text = " ".join(soup.get_text(separator=" ").split())
    return text[:max_chars]


async def _fetch_via_crawl4ai(
    url: str,
    max_chars: int = DEFAULT_MAX_CHARS,
    errors: list[str] | None = None,
) -> str | None:
    """Attempt to crawl using optional crawl4ai package if installed."""
    try:
        crawl4ai_mod = importlib.import_module("crawl4ai")
    except ImportError:
        return None

    async_crawler_cls = getattr(crawl4ai_mod, "AsyncWebCrawler", None)
    if async_crawler_cls is None:
        return None

    try:
        async with async_crawler_cls() as crawler:
            result: Any = await crawler.arun(url=url)
            markdown = getattr(result, "markdown", None) or getattr(
                result, "cleaned_html", None
            )
            if markdown:
                cleaned = " ".join(str(markdown).split())
                return cleaned[:max_chars]
    except Exception as exc:  # noqa: BLE001
        logger.warning("crawl4ai failed for %s (%s); falling back to httpx.", url, exc)
        if errors is not None:
            errors.append(f"crawler: {type(exc).__name__}: {exc}")
    return None


def _fetch_via_httpx_sync(
    url: str,
    timeout: float = DEFAULT_TIMEOUT,
    max_chars: int = DEFAULT_MAX_CHARS,
    errors: list[str] | None = None,
) -> str | None:
    """Fallback synchronous fetch using httpx.get + BeautifulSoup."""
    try:
        response = httpx.get(
            url,
            timeout=timeout,
            follow_redirects=True,
            headers={"User-Agent": USER_AGENT},
        )
        if response.status_code != 200:
            logger.warning(
                "Crawler fallback got HTTP %s for %s", response.status_code, url
            )
            return None

        content_type = response.headers.get("content-type", "").lower()
        if "html" in content_type or not content_type:
            text = extract_clean_text_from_html(response.text, max_chars=max_chars)
        else:
            text = " ".join(response.text.split())[:max_chars]

        return text or None
    except (httpx.RequestError, httpx.TimeoutException) as exc:
        logger.warning("Crawler fallback request failed for %s: %s", url, exc)
        if errors is not None:
            errors.append(f"crawler: {type(exc).__name__}: {exc}")
        return None
    except Exception as exc:  # noqa: BLE001
        logger.warning("Unexpected crawler fallback error for %s: %s", url, exc)
        if errors is not None:
            errors.append(f"crawler: {type(exc).__name__}: {exc}")
        return None


async def fetch_article_text(
    url: str,
    timeout: float = DEFAULT_TIMEOUT,
    max_chars: int = DEFAULT_MAX_CHARS,
    errors: list[str] | None = None,
) -> str | None:
    """
    Fetch and clean article text for a URL.
    Tries crawl4ai if available, otherwise falls back to httpx.get + BeautifulSoup.
    """
    text = await _fetch_via_crawl4ai(url, max_chars=max_chars, errors=errors)
    if text:
        return text
    return await asyncio.to_thread(
        _fetch_via_httpx_sync, url, timeout=timeout, max_chars=max_chars, errors=errors
    )


async def enrich_top_trends(
    briefs: list[TrendBrief],
    top_n: int = 3,
    timeout: float = DEFAULT_TIMEOUT,
    max_chars: int = DEFAULT_MAX_CHARS,
    errors: list[str] | None = None,
) -> list[TrendBrief]:
    """
    Enrich the top N ranked TrendBrief items with full article text while keeping
    their original content_hash intact for deduplication consistency.
    """
    if not briefs or top_n <= 0:
        return list(briefs)

    target_count = min(top_n, len(briefs))
    tasks = [
        fetch_article_text(
            brief.source_url, timeout=timeout, max_chars=max_chars, errors=errors
        )
        for brief in briefs[:target_count]
    ]
    fetched_texts = await asyncio.gather(*tasks, return_exceptions=True)

    enriched: list[TrendBrief] = []
    for idx, brief in enumerate(briefs):
        if idx < target_count:
            result = fetched_texts[idx]
            if isinstance(result, Exception):
                if errors is not None:
                    errors.append(f"crawler: {type(result).__name__}: {result}")
                enriched.append(brief)
                continue
            if isinstance(result, str) and result.strip():
                enriched_summary = result.strip()[:max_chars]
                enriched.append(brief.model_copy(update={"summary": enriched_summary}))
                continue
        enriched.append(brief)

    return enriched
