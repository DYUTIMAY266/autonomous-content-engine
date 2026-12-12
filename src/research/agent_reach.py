"""
Agent Reach CLI Research Adapter

Safely executes bounded read-only `agent-reach` CLI commands if installed.
"""

from __future__ import annotations

import asyncio
import json
import logging
import shutil
import subprocess  # nosec B404 - subprocess for Agent Reach CLI only
from datetime import UTC, datetime
from typing import Any

from src.schemas.models import TrendBrief

logger = logging.getLogger(__name__)

DEFAULT_TIMEOUT_SECONDS = 15
ALLOWED_PLATFORMS = {"reddit", "hackernews", "arxiv", "youtube", "x", "blog", "other"}


def _parse_agent_reach_output(raw_stdout: str) -> list[TrendBrief]:
    """Parse JSON stdout from agent-reach CLI into TrendBrief objects."""
    data = json.loads(raw_stdout)
    items: list[dict[str, Any]]
    if isinstance(data, list):
        items = data
    elif isinstance(data, dict):
        items = data.get("results") or data.get("items") or []
    else:
        return []

    briefs: list[TrendBrief] = []
    for item in items:
        if not isinstance(item, dict):
            continue

        title = (item.get("title") or "").strip()
        source_url = (item.get("url") or item.get("source_url") or "").strip()
        if not title or not source_url.startswith(("http://", "https://")):
            continue

        summary = (item.get("summary") or item.get("text") or title).strip()[:4000]
        raw_platform = str(
            item.get("platform") or item.get("source_platform") or "other"
        ).lower()
        platform = raw_platform if raw_platform in ALLOWED_PLATFORMS else "other"

        author = item.get("author")
        published_at = None
        if item.get("published_at"):
            try:
                published_at = datetime.fromisoformat(str(item["published_at"]))
                if published_at.tzinfo is None:
                    published_at = published_at.replace(tzinfo=UTC)
            except ValueError:
                published_at = None

        raw_signals = item.get("engagement_signals") or {}
        signals: dict[str, int] = {}
        if isinstance(raw_signals, dict):
            for k, v in raw_signals.items():
                try:
                    signals[str(k)] = int(v)
                except (TypeError, ValueError):
                    continue

        brief = TrendBrief.create(
            title=title[:500],
            summary=summary,
            source_url=source_url,
            source_platform=platform,
            author=str(author)[:200] if author else None,
            published_at=published_at,
            engagement_signals=signals,
        )
        briefs.append(brief)

    return briefs


def fetch_agent_reach_trends_sync(
    query: str = "AI agents LLM",
    timeout_seconds: int = DEFAULT_TIMEOUT_SECONDS,
) -> list[TrendBrief]:
    """
    Run bounded read-only agent-reach CLI search if installed.
    Returns [] cleanly with a warning if CLI is absent, times out, or fails.
    """
    binary = shutil.which("agent-reach")
    if not binary:
        logger.warning(
            "agent-reach CLI not found on PATH; skipping agent-reach source."
        )
        return []

    cmd = [binary, "search", query, "--json", "--limit", "10"]
    try:
        proc = subprocess.run(  # nosec B603 - cmd from fixed components, no user input
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout_seconds,
            check=False,
        )
    except subprocess.TimeoutExpired:
        logger.warning(
            "agent-reach CLI timed out after %ss; skipping.", timeout_seconds
        )
        return []
    except (subprocess.SubprocessError, OSError) as exc:
        logger.warning("agent-reach CLI failed to execute: %s", exc)
        return []

    if proc.returncode != 0:
        logger.warning(
            "agent-reach CLI exited with code %s: %s",
            proc.returncode,
            (proc.stderr or "").strip()[:300],
        )
        return []

    if not proc.stdout.strip():
        logger.warning("agent-reach CLI returned empty output.")
        return []

    try:
        return _parse_agent_reach_output(proc.stdout)
    except (json.JSONDecodeError, ValueError) as exc:
        logger.warning("Failed to parse agent-reach CLI output: %s", exc)
        return []


async def fetch_agent_reach_trends(
    query: str = "AI agents LLM",
    timeout_seconds: int = DEFAULT_TIMEOUT_SECONDS,
) -> list[TrendBrief]:
    """Async wrapper for bounded agent-reach CLI execution."""
    return await asyncio.to_thread(
        fetch_agent_reach_trends_sync,
        query=query,
        timeout_seconds=timeout_seconds,
    )
