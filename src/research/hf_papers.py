"""
Hugging Face Daily Papers Research Adapter

Queries keyless HF API for curated AI/ML papers with upvotes, GitHub links, summaries.
"""

from __future__ import annotations

import logging
from datetime import datetime

import httpx

from src.schemas.models import TrendBrief

logger = logging.getLogger(__name__)

HF_DAILY_PAPERS_URL = "https://huggingface.co/api/daily_papers"
DEFAULT_LIMIT = 20
DEFAULT_TIMEOUT = 15.0


async def fetch_hf_papers(
    limit: int = DEFAULT_LIMIT,
    client: httpx.AsyncClient | None = None,
    errors: list[str] | None = None,
) -> list[TrendBrief]:
    """
    Fetch trending AI/ML papers from Hugging Face Daily Papers API.
    Returns normalized TrendBrief objects.
    """
    briefs: list[TrendBrief] = []
    should_close_client = False

    if client is None:
        client = httpx.AsyncClient(timeout=DEFAULT_TIMEOUT)
        should_close_client = True

    try:
        response = await client.get(HF_DAILY_PAPERS_URL)
        if response.status_code != 200:
            logger.warning(
                "HF Daily Papers API returned status %s", response.status_code
            )
            if errors is not None:
                errors.append(
                    f"hf_papers: HTTPError: HF Daily Papers API returned status {response.status_code}"
                )
            return briefs

        data = response.json()
        papers = data if isinstance(data, list) else data.get("papers", [])

        for paper in papers[:limit]:
            try:
                paper_id = paper.get("paper", {}).get("id") or paper.get("id")
                if not paper_id:
                    continue

                title = (
                    paper.get("paper", {}).get("title")
                    or paper.get("title", "").strip()
                )
                if not title:
                    continue

                # Build summary from paper metadata
                paper_meta = paper.get("paper", {})
                authors = paper_meta.get("authors", [])
                author_names = (
                    ", ".join(a.get("name", "") for a in authors)
                    if authors
                    else "Unknown"
                )
                published_at_str = paper_meta.get("publishedAt") or paper.get(
                    "publishedAt"
                )
                published_at = None
                if published_at_str:
                    try:
                        published_at = datetime.fromisoformat(published_at_str)
                    except ValueError:
                        pass

                # Upvotes as engagement signal
                upvotes = paper.get("upvotes", 0) or paper_meta.get("upvotes", 0)

                # GitHub link if available
                github_url = paper_meta.get("githubUrl") or paper.get("githubUrl")
                source_url = f"https://huggingface.co/papers/{paper_id}"
                if github_url:
                    source_url = github_url

                summary_parts = []
                if paper_meta.get("summary"):
                    summary_parts.append(paper_meta["summary"][:500])
                if authors:
                    summary_parts.append(f"Authors: {author_names}")
                if paper_meta.get("tags"):
                    summary_parts.append(f"Tags: {', '.join(paper_meta['tags'][:5])}")

                brief = TrendBrief.create(
                    title=title,
                    summary=" | ".join(summary_parts)
                    if summary_parts
                    else f"HF Daily Paper: {title}",
                    source_url=source_url,
                    source_platform="arxiv",
                    author=author_names,
                    published_at=published_at,
                    engagement_signals={"upvotes": upvotes, "comments": 0},
                )
                briefs.append(brief)

            except Exception as e:  # noqa: BLE001
                logger.warning("Failed to parse HF paper: %s", e)
                if errors is not None:
                    errors.append(f"hf_papers: {type(e).__name__}: {e}")
                continue

    except httpx.HTTPError as e:
        logger.warning("HF Daily Papers HTTP error: %s", e)
        if errors is not None:
            errors.append(f"hf_papers: {type(e).__name__}: {e}")
    except Exception as e:  # noqa: BLE001
        logger.warning("HF Daily Papers unexpected error: %s", e)
        if errors is not None:
            errors.append(f"hf_papers: {type(e).__name__}: {e}")
    finally:
        if should_close_client:
            await client.aclose()

    return briefs


if __name__ == "__main__":
    import asyncio

    async def main():
        briefs = await fetch_hf_papers()
        for b in briefs:
            print(f"- {b.title} (upvotes: {b.engagement_signals.get('upvotes', 0)})")

    asyncio.run(main())
