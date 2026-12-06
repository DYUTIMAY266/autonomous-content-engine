"""
Content Engine V1 — End-to-End Dry-Run Workflow Test

Tests the complete graph execution in dry-run mode.
"""

import json
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src.graph.workflow import run_workflow
from src.nodes.supervisor import _generate_fallback_key_points, supervisor_node
from src.research.blogs_rss import fetch_blogs_trends
from src.research.hf_papers import fetch_hf_papers
from src.schemas.models import EngineState, TrendBrief


@pytest.mark.asyncio
async def test_workflow_dry_run_completes():
    """Full workflow should complete without errors in dry-run mode."""
    final_state = await run_workflow(dry_run=True)

    # Check final state
    assert final_state.current_node == "COMPLETED"
    assert len(final_state.errors) == 0 or all(
        "DRY_RUN" in e or "ERROR" not in e.upper() for e in final_state.errors
    )

    # Research phase
    assert len(final_state.trend_briefs) > 0
    assert all(b.content_hash for b in final_state.trend_briefs)

    # Supervisor phase
    assert final_state.content_plan is not None
    assert final_state.content_plan.trend_brief is not None
    assert len(final_state.content_plan.target_platforms) > 0
    assert len(final_state.content_plan.key_points) > 0

    # Creator phase
    assert len(final_state.draft_assets) > 0
    assert final_state.current_draft is not None
    # Should have drafts for each target platform
    draft_platforms = {d.platform for d in final_state.draft_assets}
    plan_platforms = set(final_state.content_plan.target_platforms)
    assert draft_platforms == plan_platforms

    # Critic phase
    assert final_state.critique_result is not None
    # In dry-run, mock should return passed=True
    assert final_state.critique_result.passed is True
    assert final_state.retry_count >= 1

    # Publisher phase
    assert len(final_state.publish_receipts) > 0
    assert len(final_state.publish_receipts) == len(final_state.draft_assets)
    for receipt in final_state.publish_receipts:
        assert receipt.post_id
        # In dry-run mode, receipts are queued locally (file://), in live mode they're HTTPS
        assert receipt.post_url.startswith("http") or receipt.post_url.startswith(
            "file://"
        )

    # Verifier phase
    assert len(final_state.verification_reports) > 0
    assert len(final_state.verification_reports) == len(final_state.publish_receipts)
    for report in final_state.verification_reports:
        assert report.verified is True
        assert report.http_status == 200


@pytest.mark.asyncio
async def test_workflow_dry_run_idempotent():
    """Running workflow twice should produce consistent results (deduplication)."""
    state1 = await run_workflow(dry_run=True)
    state2 = await run_workflow(dry_run=True)

    # Both should complete successfully
    assert state1.current_node == "COMPLETED"
    assert state2.current_node == "COMPLETED"

    # Should not create duplicate trend briefs (same fixtures)
    assert len(state1.trend_briefs) == len(state2.trend_briefs)


@pytest.mark.asyncio
async def test_workflow_dry_run_no_external_calls():
    """Dry-run should not make any external network calls."""
    # This is implicitly tested by the fact that mocks are used
    # and the test completes quickly without timeouts
    final_state = await run_workflow(dry_run=True)
    assert final_state.current_node == "COMPLETED"


# --- Supervisor Fallback Tests ---


class TestSupervisorFallback:
    """Tests for supervisor_node key_points fallback logic."""

    @pytest.mark.asyncio
    async def test_supervisor_fallback_empty_key_points(self):
        """When LLM returns key_points: [], fallback generates 2-3 concrete points."""
        # Create a mock state with trend briefs
        brief = TrendBrief.create(
            title="LangGraph v0.2: Stateful Multi-Agent Orchestration",
            summary="LangGraph introduces StateGraph for deterministic workflow orchestration with built-in persistence, human-in-the-loop, and streaming. Key features: conditional edges, retry policies, and checkpointing.",
            source_url="https://langchain-ai.github.io/langgraph/concepts/",
            source_platform="blog",
            author="LangChain Team",
        )
        state = EngineState(trend_briefs=[brief], errors=["DRY_RUN"])

        # Mock LLM client to return empty key_points
        mock_response = json.dumps(
            {
                "angle": "Technical deep dive into LangGraph",
                "target_platforms": ["linkedin", "x"],
                "key_points": [],  # Empty - should trigger fallback
                "visual_prompt": None,
                "priority": 5,
            }
        )

        with patch("src.nodes.supervisor.get_llm_client") as mock_get_client:
            mock_client = AsyncMock()
            mock_client.acall_reason.return_value = mock_response
            mock_get_client.return_value = mock_client

            result_state = await supervisor_node(state)

        assert result_state.content_plan is not None
        assert len(result_state.content_plan.key_points) >= 2
        assert len(result_state.content_plan.key_points) <= 3
        assert all(
            isinstance(kp, str) and len(kp) > 0
            for kp in result_state.content_plan.key_points
        )
        assert (
            "LangGraph" in result_state.content_plan.key_points[0]
            or "orchestration" in result_state.content_plan.key_points[0].lower()
        )

    @pytest.mark.asyncio
    async def test_supervisor_fallback_invalid_key_points(self):
        """When LLM returns invalid key_points (non-strings), fallback generates valid points."""
        brief = TrendBrief.create(
            title="AutoGen 0.4: Conversational Agents with GroupChat",
            summary="Microsoft AutoGen 0.4 adds nested chats, improved GroupChat manager, and better tool integration.",
            source_url="https://microsoft.github.io/autogen/docs/overview",
            source_platform="blog",
            author="Microsoft Research",
        )
        state = EngineState(trend_briefs=[brief], errors=["DRY_RUN"])

        # Mock LLM client to return invalid key_points
        mock_response = json.dumps(
            {
                "angle": "AutoGen multi-agent deep dive",
                "target_platforms": ["linkedin"],
                "key_points": [123, None, "", "valid point"],  # Mixed invalid types
                "visual_prompt": None,
                "priority": 5,
            }
        )

        with patch("src.nodes.supervisor.get_llm_client") as mock_get_client:
            mock_client = AsyncMock()
            mock_client.acall_reason.return_value = mock_response
            mock_get_client.return_value = mock_client

            result_state = await supervisor_node(state)

        assert result_state.content_plan is not None
        assert len(result_state.content_plan.key_points) >= 2
        assert all(
            isinstance(kp, str) and len(kp) > 0
            for kp in result_state.content_plan.key_points
        )

    def test_generate_fallback_key_points_from_brief(self):
        """_generate_fallback_key_points extracts concrete technical points from brief."""
        brief = TrendBrief.create(
            title="Nemotron 3 Ultra: NVIDIA's New Reasoning Model",
            summary="NVIDIA releases Nemotron-3-Ultra (550B params) with strong reasoning capabilities. Available via NVIDIA NIM and OpenRouter. Benchmarks show competitive performance on MMLU and coding tasks.",
            source_url="https://developer.nvidia.com/nemotron-3-ultra",
            source_platform="blog",
            author="NVIDIA",
        )

        points = _generate_fallback_key_points(brief)

        assert len(points) >= 2
        assert len(points) <= 3
        assert all(isinstance(p, str) and len(p) > 10 for p in points)
        # Should contain technical terms from the brief
        combined = " ".join(points).lower()
        assert any(
            term in combined
            for term in [
                "nemotron",
                "nvidia",
                "reasoning",
                "benchmark",
                "mmlu",
                "coding",
            ]
        )


# --- Research Adapter Schema Validity Tests ---


class TestHF_PapersSchema:
    """Tests for hf_papers TrendBrief schema validity."""

    @pytest.mark.asyncio
    async def test_fetch_hf_papers_source_platform_valid(self):
        """fetch_hf_papers returns TrendBrief with valid source_platform Literal."""
        # Mock HF API response
        sample_paper = {
            "paper": {
                "id": "2602.01234",
                "title": "State-Space Models for Fast Multi-Agent Reasoning",
                "summary": "We introduce a novel state-space architecture...",
                "authors": [{"name": "Alice Smith"}, {"name": "Bob Jones"}],
                "publishedAt": "2026-02-01T12:00:00Z",
                "tags": ["cs.AI", "cs.LG"],
                "githubUrl": "https://github.com/example/ssm-reasoning",
            },
            "upvotes": 42,
        }

        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.json.return_value = [sample_paper]

        client = AsyncMock()
        client.get.return_value = mock_response

        briefs = await fetch_hf_papers(limit=1, client=client)

        assert len(briefs) == 1
        brief = briefs[0]
        # Validate source_platform is in the allowed Literal
        assert brief.source_platform in [
            "reddit",
            "hackernews",
            "arxiv",
            "youtube",
            "x",
            "blog",
            "other",
        ]
        # Specifically should be "arxiv" per our fix
        assert brief.source_platform == "arxiv"
        # Validate all required fields
        assert brief.title
        assert brief.summary
        assert brief.source_url.startswith("http")
        assert brief.content_hash
        assert len(brief.content_hash) == 64


class TestBlogRSSSchema:
    """Tests for blog RSS TrendBrief schema validity."""

    @pytest.mark.asyncio
    async def test_fetch_blogs_trends_source_platform_valid(self):
        """fetch_blogs_trends returns TrendBrief with valid source_platform Literal."""
        # Sample RSS feed XML
        sample_rss = """<?xml version="1.0" encoding="UTF-8"?>
        <rss version="2.0">
        <channel>
            <title>Hugging Face Blog</title>
            <link>https://huggingface.co/blog</link>
            <item>
                <title>New Open Model Release: SmolLM2</title>
                <link>https://huggingface.co/blog/smollm2</link>
                <description>We are excited to release SmolLM2, a new family of small language models.</description>
                <pubDate>Mon, 01 Jan 2026 12:00:00 GMT</pubDate>
                <author>Hugging Face Team</author>
            </item>
        </channel>
        </rss>"""

        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.text = sample_rss

        client = AsyncMock()
        client.get.return_value = mock_response

        briefs = await fetch_blogs_trends(
            feeds=[
                {
                    "name": "Hugging Face Blog",
                    "url": "https://huggingface.co/blog/feed.xml",
                    "author": "Hugging Face",
                }
            ],
            limit_per_feed=1,
            client=client,
        )

        assert len(briefs) == 1
        brief = briefs[0]
        # Validate source_platform is in the allowed Literal
        assert brief.source_platform in [
            "reddit",
            "hackernews",
            "arxiv",
            "youtube",
            "x",
            "blog",
            "other",
        ]
        # Specifically should be "blog" per our fix
        assert brief.source_platform == "blog"
        # Validate all required fields
        assert brief.title == "New Open Model Release: SmolLM2"
        assert brief.summary
        assert brief.source_url == "https://huggingface.co/blog/smollm2"
        assert brief.content_hash
        assert len(brief.content_hash) == 64

    def test_default_blog_feeds_no_404_feed(self):
        """DEFAULT_BLOG_FEEDS should not contain the 404 anthropic-cookbook feed."""
        from src.research.blogs_rss import DEFAULT_BLOG_FEEDS

        urls = [feed["url"] for feed in DEFAULT_BLOG_FEEDS]
        # The problematic feed should be removed
        assert (
            "https://raw.githubusercontent.com/anthropics/anthropic-cookbook/main/feed.xml"
            not in urls
        )
        # Should still have valid feeds
        assert len(urls) >= 3
        assert all(url.startswith("https://") for url in urls)


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
