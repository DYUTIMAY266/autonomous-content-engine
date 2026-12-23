"""
Content Engine V1 — Research Adapters & Ingestion Unit Tests

All tests are 100% offline and deterministic: zero live network calls.
Mocks httpx, subprocess, and filesystem calls cleanly.
"""

from __future__ import annotations

import json
import subprocess
import tempfile
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest

from src.nodes.researcher import FIXTURE_TRENDS, researcher_node
from src.research import (
    ResearchOrchestrator,
    compute_engagement_score,
    enrich_top_trends,
    fetch_article_text,
    fetch_arxiv_trends,
    fetch_hn_trends,
    fetch_reddit_trends,
)
from src.research.agent_reach import fetch_agent_reach_trends_sync
from src.research.crawler import extract_clean_text_from_html
from src.schemas.models import EngineState, TrendBrief
from src.storage import db
from src.storage.db import init_db, upsert_trend_brief


@pytest.fixture
def temp_test_db(monkeypatch: pytest.MonkeyPatch):
    """Provide an isolated temporary SQLite database for testing."""
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
        temp_path = Path(f.name)

    monkeypatch.setattr(db, "DB_PATH", temp_path)
    init_db()

    yield temp_path

    if temp_path.exists():
        temp_path.unlink()


# Sample XML fixture for ArXiv Atom API
SAMPLE_ARXIV_ATOM = """<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns="http://www.w3.org/2005/Atom">
  <entry>
    <id>http://arxiv.org/abs/2602.01234v1</id>
    <title>State-Space Models for Fast Multi-Agent Reasoning</title>
    <summary>We introduce a novel state-space architecture for multi-agent reasoning that achieves sub-quadratic complexity.</summary>
    <link href="http://arxiv.org/abs/2602.01234v1" rel="alternate" type="text/html"/>
    <author><name>Alice Smith</name></author>
    <author><name>Bob Jones</name></author>
    <published>2026-02-01T12:00:00Z</published>
  </entry>
  <entry>
    <id>http://arxiv.org/abs/2602.05678v1</id>
    <title>Scaling Laws for Autonomous Code Synthesis</title>
    <summary>Empirical investigation into scaling compute for agentic coding pipelines.</summary>
    <link href="http://arxiv.org/abs/2602.05678v1" rel="alternate" type="text/html"/>
    <author><name>Carol Danvers</name></author>
    <published>2026-02-02T15:30:00Z</published>
  </entry>
</feed>
"""


# --- Hacker News Adapter Tests ---


class TestHNAdapter:
    @pytest.mark.asyncio
    async def test_fetch_hn_trends_success(self):
        sample_hits = [
            {
                "objectID": "1001",
                "title": "Show HN: Open-Source AI Agent Framework",
                "url": "https://github.com/example/agent",
                "story_text": "We built a new agent runtime in Rust.",
                "author": "techbuilder",
                "points": 185,
                "num_comments": 42,
                "created_at_i": 1770000000,
            },
            {
                "objectID": "1002",
                "title": "Ask HN: What is your production LLM stack in 2026?",
                "url": "",  # Empty URL should fall back to HN item link
                "story_text": "Curious how teams handle multi-agent routing.",
                "author": "curious_dev",
                "points": 95,
                "num_comments": 88,
                "created_at_i": 1770000100,
            },
        ]

        mock_response = MagicMock(spec=httpx.Response)
        mock_response.status_code = 200
        mock_response.json.return_value = {"hits": sample_hits}

        client = AsyncMock(spec=httpx.AsyncClient)
        client.get.return_value = mock_response

        briefs = await fetch_hn_trends(queries=["AI agent"], client=client)

        assert len(briefs) == 2
        assert briefs[0].title == "Show HN: Open-Source AI Agent Framework"
        assert briefs[0].source_url == "https://github.com/example/agent"
        assert briefs[0].source_platform == "hackernews"
        assert briefs[0].engagement_signals == {"points": 185, "comments": 42}
        assert briefs[0].author == "techbuilder"

        # Check fallback permalink
        assert briefs[1].source_url == "https://news.ycombinator.com/item?id=1002"

    @pytest.mark.asyncio
    async def test_fetch_hn_trends_http_error_resilience(self):
        mock_response = MagicMock(spec=httpx.Response)
        mock_response.status_code = 500

        client = AsyncMock(spec=httpx.AsyncClient)
        client.get.return_value = mock_response

        briefs = await fetch_hn_trends(queries=["LLM"], client=client)
        assert briefs == []

    @pytest.mark.asyncio
    async def test_fetch_hn_trends_timeout_resilience(self):
        client = AsyncMock(spec=httpx.AsyncClient)
        client.get.side_effect = httpx.TimeoutException("Timed out")

        briefs = await fetch_hn_trends(queries=["LLM"], client=client)
        assert briefs == []


# --- Reddit Adapter Tests ---

# Sample RSS XML fixture for Reddit RSS feed
SAMPLE_REDDIT_RSS = """<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns="http://www.w3.org/2005/Atom">
  <title>r/LocalLLaMA - Hot</title>
  <link href="https://www.reddit.com/r/LocalLLaMA/hot/"/>
  <entry>
    <title>Stickied Weekly Discussion</title>
    <link href="https://reddit.com/r/LocalLLaMA/sticky"/>
    <author><name>reddit_bot</name></author>
    <summary>Weekly stickied post</summary>
  </entry>
  <entry>
    <title>Run 70B Models Locally at 40 t/s</title>
    <link href="https://reddit.com/r/LocalLLaMA/comments/abc123/benchmark"/>
    <author><name>local_quant</name></author>
    <summary>Detailed benchmark on modern unified memory hardware.</summary>
    <published>2026-02-01T12:00:00Z</published>
  </entry>
</feed>
"""


class TestRedditAdapter:
    @pytest.mark.asyncio
    async def test_fetch_reddit_trends_success(self):
        mock_response = MagicMock(spec=httpx.Response)
        mock_response.status_code = 200
        mock_response.text = SAMPLE_REDDIT_RSS

        client = AsyncMock(spec=httpx.AsyncClient)
        client.get.return_value = mock_response

        briefs = await fetch_reddit_trends(subreddits=["LocalLLaMA"], client=client)

        # Stickied post must be filtered out (by title pattern)
        assert len(briefs) == 1
        assert briefs[0].title == "Run 70B Models Locally at 40 t/s"
        assert briefs[0].source_platform == "reddit"
        # RSS doesn't have engagement signals, defaults to 0
        assert briefs[0].engagement_signals == {"upvotes": 0, "comments": 0}
        assert "LocalLLaMA" in briefs[0].source_url

    @pytest.mark.asyncio
    async def test_fetch_reddit_rate_limit_resilience(self):
        mock_response = MagicMock(spec=httpx.Response)
        mock_response.status_code = 429

        client = AsyncMock(spec=httpx.AsyncClient)
        client.get.return_value = mock_response

        briefs = await fetch_reddit_trends(subreddits=["LocalLLaMA"], client=client)
        assert briefs == []


# --- ArXiv Adapter Tests ---


class TestArXivAdapter:
    @pytest.mark.asyncio
    async def test_fetch_arxiv_trends_success(self):
        mock_response = MagicMock(spec=httpx.Response)
        mock_response.status_code = 200
        mock_response.text = SAMPLE_ARXIV_ATOM

        client = AsyncMock(spec=httpx.AsyncClient)
        client.get.return_value = mock_response

        briefs = await fetch_arxiv_trends(
            search_queries=["cat:cs.AI"],
            rate_limit_delay=0.0,
            client=client,
        )

        assert len(briefs) == 2
        assert briefs[0].title == "State-Space Models for Fast Multi-Agent Reasoning"
        assert briefs[0].source_platform == "arxiv"
        assert briefs[0].author == "Alice Smith, Bob Jones"
        assert "sub-quadratic complexity" in briefs[0].summary
        assert briefs[0].source_url == "http://arxiv.org/abs/2602.01234v1"

    @pytest.mark.asyncio
    async def test_fetch_arxiv_trends_error_resilience(self):
        client = AsyncMock(spec=httpx.AsyncClient)
        client.get.side_effect = httpx.RequestError("Network unreachable")

        briefs = await fetch_arxiv_trends(rate_limit_delay=0.0, client=client)
        assert briefs == []


# --- Agent Reach CLI Adapter Tests ---


class TestAgentReachAdapter:
    def test_agent_reach_cli_missing(self, monkeypatch: pytest.MonkeyPatch):
        monkeypatch.setattr("shutil.which", lambda _: None)
        briefs = fetch_agent_reach_trends_sync()
        assert briefs == []

    def test_agent_reach_cli_success(self, monkeypatch: pytest.MonkeyPatch):
        sample_output = json.dumps(
            [
                {
                    "title": "Deep dive into Autonomous Agent Sandboxes",
                    "url": "https://x.com/agent_builder/status/1234567890",
                    "text": "Thread analyzing sandbox isolation benchmarks.",
                    "platform": "x",
                    "author": "agent_builder",
                    "engagement_signals": {"likes": 350, "retweets": 80},
                }
            ]
        )

        monkeypatch.setattr("shutil.which", lambda _: "/usr/local/bin/agent-reach")
        mock_proc = MagicMock()
        mock_proc.returncode = 0
        mock_proc.stdout = sample_output
        mock_proc.stderr = ""
        monkeypatch.setattr("subprocess.run", lambda *args, **kwargs: mock_proc)

        briefs = fetch_agent_reach_trends_sync()
        assert len(briefs) == 1
        assert briefs[0].title == "Deep dive into Autonomous Agent Sandboxes"
        assert briefs[0].source_platform == "x"
        assert briefs[0].engagement_signals == {"likes": 350, "retweets": 80}

    def test_agent_reach_cli_timeout(self, monkeypatch: pytest.MonkeyPatch):
        monkeypatch.setattr("shutil.which", lambda _: "/usr/local/bin/agent-reach")

        def _timeout(*args, **kwargs):
            raise subprocess.TimeoutExpired(cmd=["agent-reach"], timeout=10)

        monkeypatch.setattr("subprocess.run", _timeout)
        briefs = fetch_agent_reach_trends_sync()
        assert briefs == []

    def test_agent_reach_cli_nonzero_exit(self, monkeypatch: pytest.MonkeyPatch):
        monkeypatch.setattr("shutil.which", lambda _: "/usr/local/bin/agent-reach")
        mock_proc = MagicMock()
        mock_proc.returncode = 1
        mock_proc.stdout = ""
        mock_proc.stderr = "Permission denied or invalid login"
        monkeypatch.setattr("subprocess.run", lambda *args, **kwargs: mock_proc)

        briefs = fetch_agent_reach_trends_sync()
        assert briefs == []


# --- Crawler & Content Enrichment Tests ---


class TestCrawler:
    def test_extract_clean_text_from_html(self):
        dirty_html = """
        <html>
            <head><title>Test Article</title></head>
            <body>
                <nav><a href="/">Home</a><a href="/about">About</a></nav>
                <script>console.log("tracking code");</script>
                <style>body { font-size: 14px; }</style>
                <article>
                    <h1>Groundbreaking Agent Architecture</h1>
                    <p>This is the core substance of the technical article with real benchmarks.</p>
                </article>
                <footer>Copyright 2026, All Rights Reserved.</footer>
            </body>
        </html>
        """
        clean_text = extract_clean_text_from_html(dirty_html, max_chars=500)
        assert "tracking code" not in clean_text
        assert "font-size" not in clean_text
        assert "Home About" not in clean_text
        assert "Copyright" not in clean_text
        assert "Groundbreaking Agent Architecture" in clean_text
        assert "real benchmarks" in clean_text

    @pytest.mark.asyncio
    async def test_fetch_article_text_fallback_httpx(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        mock_response = MagicMock(spec=httpx.Response)
        mock_response.status_code = 200
        mock_response.headers = {"content-type": "text/html; charset=utf-8"}
        mock_response.text = "<article><p>Parsed body text for tests.</p></article>"

        monkeypatch.setattr("httpx.get", lambda *args, **kwargs: mock_response)
        # Ensure crawl4ai does not intercept
        monkeypatch.setattr(
            "importlib.import_module", lambda name: (_ for _ in ()).throw(ImportError)
        )

        text = await fetch_article_text("https://example.com/post")
        assert text == "Parsed body text for tests."

    @pytest.mark.asyncio
    async def test_enrich_top_trends(self, monkeypatch: pytest.MonkeyPatch):
        briefs = [
            TrendBrief.create(
                title=f"Trend {i}",
                summary=f"Brief summary {i}",
                source_url=f"https://example.com/item/{i}",
                source_platform="hackernews",
            )
            for i in range(5)
        ]

        async def _mock_fetch(url: str, **kwargs):
            return f"Full extracted article content from {url}"

        monkeypatch.setattr("src.research.crawler.fetch_article_text", _mock_fetch)

        enriched = await enrich_top_trends(briefs, top_n=2)
        assert len(enriched) == 5

        # Top 2 enriched
        assert enriched[0].summary.startswith("Full extracted article content")
        assert enriched[1].summary.startswith("Full extracted article content")
        # Remaining 3 preserved original summary
        assert enriched[2].summary == "Brief summary 2"
        assert enriched[3].summary == "Brief summary 3"
        # Content hash remains consistent with original identity
        assert enriched[0].content_hash == briefs[0].content_hash


# --- ResearchOrchestrator & Partial Failure Tests ---


class TestResearchOrchestrator:
    @pytest.mark.asyncio
    async def test_partial_failure_resilience(self, monkeypatch: pytest.MonkeyPatch):
        """If Reddit fails (e.g. 429) while HN and ArXiv succeed, orchestrator still returns valid results."""
        brief_hn = TrendBrief.create(
            title="HN Story",
            summary="HN Summary",
            source_url="https://news.ycombinator.com/item?id=1",
            source_platform="hackernews",
            engagement_signals={"points": 200, "comments": 50},
        )
        brief_arxiv = TrendBrief.create(
            title="ArXiv Preprint",
            summary="ArXiv Summary",
            source_url="http://arxiv.org/abs/2602.0001",
            source_platform="arxiv",
        )

        async def _mock_hn(*args, **kwargs):
            return [brief_hn]

        async def _mock_reddit(*args, **kwargs):
            raise httpx.HTTPStatusError(
                "429 Too Many Requests", request=MagicMock(), response=MagicMock()
            )

        async def _mock_arxiv(*args, **kwargs):
            return [brief_arxiv]

        async def _mock_reach(*args, **kwargs):
            return []

        async def _mock_hf_papers(*args, **kwargs):
            return []

        async def _mock_blogs(*args, **kwargs):
            return []

        async def _mock_enrich(items, **kwargs):
            return items

        monkeypatch.setattr("src.research.fetch_hn_trends", _mock_hn)
        monkeypatch.setattr("src.research.fetch_reddit_trends", _mock_reddit)
        monkeypatch.setattr("src.research.fetch_arxiv_trends", _mock_arxiv)
        monkeypatch.setattr("src.research.fetch_agent_reach_trends", _mock_reach)
        monkeypatch.setattr("src.research.fetch_hf_papers", _mock_hf_papers)
        monkeypatch.setattr("src.research.fetch_blogs_trends", _mock_blogs)
        monkeypatch.setattr("src.research.enrich_top_trends", _mock_enrich)

        orchestrator = ResearchOrchestrator(max_candidates=10, top_enrich=2)
        results = await orchestrator.gather(dedup_against_db=False, save_to_db=False)

        assert len(results) == 2
        titles = {b.title for b in results}
        assert "HN Story" in titles
        assert "ArXiv Preprint" in titles

    @pytest.mark.asyncio
    async def test_deduplication_against_sqlite(
        self, temp_test_db, monkeypatch: pytest.MonkeyPatch
    ):
        """Already seen items in SQLite must be omitted by orchestrator."""
        existing_brief = TrendBrief.create(
            title="Existing Trend",
            summary="Existing summary",
            source_url="https://example.com/existing",
            source_platform="blog",
        )
        upsert_trend_brief(existing_brief)

        new_brief = TrendBrief.create(
            title="Fresh Trend",
            summary="Fresh summary",
            source_url="https://example.com/fresh",
            source_platform="blog",
        )

        async def _mock_hn(*args, **kwargs):
            return [existing_brief, new_brief]

        async def _mock_empty(*args, **kwargs):
            return []

        async def _mock_enrich(items, **kwargs):
            return items

        monkeypatch.setattr("src.research.fetch_hn_trends", _mock_hn)
        monkeypatch.setattr("src.research.fetch_reddit_trends", _mock_empty)
        monkeypatch.setattr("src.research.fetch_arxiv_trends", _mock_empty)
        monkeypatch.setattr("src.research.fetch_agent_reach_trends", _mock_empty)
        monkeypatch.setattr("src.research.fetch_hf_papers", _mock_empty)
        monkeypatch.setattr("src.research.fetch_blogs_trends", _mock_empty)
        monkeypatch.setattr("src.research.enrich_top_trends", _mock_enrich)

        orchestrator = ResearchOrchestrator()
        results = await orchestrator.gather(dedup_against_db=True, save_to_db=True)

        # Existing trend should have been filtered out
        assert len(results) == 1
        assert results[0].title == "Fresh Trend"

    def test_compute_engagement_score(self):
        hn_brief = TrendBrief.create(
            title="HN",
            summary="Summary",
            source_url="https://news.ycombinator.com/1",
            source_platform="hackernews",
            engagement_signals={"points": 100, "comments": 25},
        )
        # points (100) + upvotes (0) + 2*comments (50) = 150
        assert compute_engagement_score(hn_brief) == 150.0

        arxiv_brief = TrendBrief.create(
            title="ArXiv",
            summary="Summary",
            source_url="http://arxiv.org/abs/2602.0001",
            source_platform="arxiv",
        )
        # base_score 0 + arxiv bonus (25) = 25.0
        assert compute_engagement_score(arxiv_brief) == 25.0


# --- Dry-Run Guardrail Tests ---


class TestDryRunZeroNetwork:
    @pytest.mark.asyncio
    async def test_dry_run_makes_zero_network_calls(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        """In dry-run mode, researcher_node must return fixture trends without invoking live collectors."""
        called_live = False

        async def _fail_if_called(*args, **kwargs):
            nonlocal called_live
            called_live = True
            raise AssertionError("Live collector was called in dry-run mode!")

        monkeypatch.setattr("src.nodes.researcher.gather_live_trends", _fail_if_called)

        state = EngineState(errors=["DRY_RUN"])
        result_state = await researcher_node(state)

        assert not called_live
        assert len(result_state.trend_briefs) == len(FIXTURE_TRENDS)
        assert result_state.trend_briefs[0].title == FIXTURE_TRENDS[0]["title"]


class TestSourceErrors:
    """Tests that research source failures are recorded in source_errors instead of silently dropped."""

    @pytest.mark.asyncio
    async def test_orchestrator_records_source_error(self, monkeypatch):
        """A failing research source records "<source>: <ExceptionType>: <message>" in errors."""
        from src.research import ResearchOrchestrator

        async def _failing_hn(*args, **kwargs):
            raise httpx.RequestError("boom", request=MagicMock())

        async def _empty(*args, **kwargs):
            return []

        monkeypatch.setattr("src.research.fetch_hn_trends", _failing_hn)
        monkeypatch.setattr("src.research.fetch_hf_papers", _empty)
        monkeypatch.setattr("src.research.fetch_blogs_trends", _empty)
        monkeypatch.setattr("src.research.fetch_arxiv_trends", _empty)
        monkeypatch.setattr("src.research.fetch_agent_reach_trends", _empty)

        async def _enrich(items, **kwargs):
            return items

        monkeypatch.setattr("src.research.enrich_top_trends", _enrich)

        errors: list[str] = []
        orchestrator = ResearchOrchestrator(max_candidates=10, top_enrich=0)
        results = await orchestrator.gather(
            dedup_against_db=False, save_to_db=False, errors=errors
        )

        assert results == []
        assert any("Hacker News" in e and "RequestError" in e for e in errors), errors
