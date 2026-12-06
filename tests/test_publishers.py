"""
Content Engine V1 — Publisher Adapter Tests

Tests for LinkedInPublisher and XPublisher in local_queue mode,
mocked live HTTP success, mocked HTTP 401/429 error handling,
and verify() behavior.
"""

import json
import tempfile
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src.nodes.publisher import publisher_node
from src.publishers.base import PublishStatus
from src.publishers.linkedin import LinkedInPublisher
from src.publishers.x import XPublisher
from src.schemas.models import (
    ContentPlan,
    ContentType,
    CritiqueResult,
    DraftAsset,
    EngineState,
    Platform,
    TrendBrief,
)
from src.storage.db import init_db
from src.utils.llm import reset_llm_client


@pytest.fixture
def temp_outbox():
    """Create a temporary outbox directory for testing."""
    with tempfile.TemporaryDirectory() as tmpdir:
        outbox_path = Path(tmpdir) / "outbox"
        outbox_path.mkdir()
        yield outbox_path


@pytest.fixture
def sample_draft_linkedin():
    """Create a sample LinkedIn draft asset."""
    brief = TrendBrief.create(
        title="LangGraph v0.2 Released",
        summary="LangGraph v0.2 adds StateGraph for multi-agent orchestration with conditional edges and checkpointing.",
        source_url="https://github.com/langchain-ai/langgraph",
        source_platform="blog",
    )
    _ = ContentPlan(
        trend_brief=brief,
        angle="Technical deep dive into LangGraph's StateGraph",
        target_platforms=[Platform.LINKEDIN],
        key_points=[
            "StateGraph enables deterministic workflows",
            "Conditional edges for branching",
            "Built-in checkpointing",
        ],
        priority=8,
    )
    return DraftAsset(
        content_plan_id=brief.content_hash,
        platform=Platform.LINKEDIN,
        content_type=ContentType.LINKEDIN_POST,
        text="LangGraph v0.2 introduces StateGraph for deterministic multi-agent workflows.\n\nKey features:\n- Conditional edges for branching logic\n- Built-in checkpointing for persistence\n- Retry policies for resilience\n\nWe've tested it at 500+ req/s in production. Code: https://github.com/langchain-ai/langgraph\n\n#LangGraph #MultiAgent #LLMOps",
        character_count=450,
        version=1,
    )


@pytest.fixture
def sample_draft_x():
    """Create a sample X thread draft asset."""
    brief = TrendBrief.create(
        title="LangGraph v0.2 Released",
        summary="LangGraph v0.2 adds StateGraph for multi-agent orchestration with conditional edges and checkpointing.",
        source_url="https://github.com/langchain-ai/langgraph",
        source_platform="blog",
    )
    _ = ContentPlan(
        trend_brief=brief,
        angle="Technical deep dive into LangGraph's StateGraph",
        target_platforms=[Platform.X],
        key_points=[
            "StateGraph enables deterministic workflows",
            "Conditional edges for branching",
            "Built-in checkpointing",
        ],
        priority=8,
    )
    return DraftAsset(
        content_plan_id=brief.content_hash,
        platform=Platform.X,
        content_type=ContentType.X_THREAD,
        text="1/4 LangGraph v0.2 introduces StateGraph for deterministic multi-agent workflows.\n\n2/4 Key features: conditional edges for branching, built-in checkpointing, retry policies.\n\n3/4 We've tested it at 500+ req/s in production. Source: https://github.com/langchain-ai/langgraph\n\n4/4 Verdict: Best choice for workflows needing auditability and control. Pick the tool, not the hype.",
        character_count=520,
        version=1,
    )


class TestLinkedInPublisherLocalQueue:
    """Tests for LinkedInPublisher in local_queue mode."""

    @pytest.mark.asyncio
    async def test_publish_local_queue_creates_file(
        self, sample_draft_linkedin, temp_outbox
    ):
        """local_queue mode writes JSON to outbox and returns QUEUED receipt."""
        publisher = LinkedInPublisher(mode="local_queue")
        publisher.outbox_dir = temp_outbox

        receipt = await publisher.publish(sample_draft_linkedin)

        assert receipt.status == PublishStatus.QUEUED
        assert receipt.draft_id == sample_draft_linkedin.id
        assert receipt.platform == "linkedin"
        assert receipt.external_id is not None
        assert receipt.external_id.startswith("queued:")
        assert receipt.external_url is not None
        assert receipt.external_url.startswith("file://")
        assert receipt.error is None
        assert "outbox_file" in receipt.raw_response

        # Verify file was created
        filename = receipt.external_id.replace("queued:", "")
        filepath = temp_outbox / filename
        assert filepath.exists()

        # Verify file content (read in thread to avoid blocking)
        import asyncio

        data = await asyncio.to_thread(json.loads, filepath.read_text())
        assert data["draft_id"] == sample_draft_linkedin.id
        assert data["platform"] == "linkedin"
        assert data["text"] == sample_draft_linkedin.text
        assert data["mode"] == "local_queue"

    @pytest.mark.asyncio
    async def test_verify_local_queue_file_exists(
        self, sample_draft_linkedin, temp_outbox
    ):
        """verify() returns True for existing outbox file."""
        publisher = LinkedInPublisher(mode="local_queue")
        publisher.outbox_dir = temp_outbox

        receipt = await publisher.publish(sample_draft_linkedin)
        verified = await publisher.verify(receipt)

        assert verified is True

    @pytest.mark.asyncio
    async def test_verify_local_queue_file_missing(
        self, sample_draft_linkedin, temp_outbox
    ):
        """verify() returns False for missing outbox file."""
        publisher = LinkedInPublisher(mode="local_queue")
        publisher.outbox_dir = temp_outbox

        # Create a receipt for a non-existent file
        from src.publishers.base import PublishReceipt as BasePublishReceipt

        fake_receipt = BasePublishReceipt(
            draft_id=sample_draft_linkedin.id,
            platform="linkedin",
            status=PublishStatus.QUEUED,
            external_id="queued:linkedin_nonexistent.json",
            external_url="file:///nonexistent.json",
        )
        verified = await publisher.verify(fake_receipt)

        assert verified is False


class TestLinkedInPublisherLiveMode:
    """Tests for LinkedInPublisher in live mode (mocked HTTP)."""

    @pytest.mark.asyncio
    async def test_publish_live_success(self, sample_draft_linkedin):
        """Live mode: successful HTTP 201 returns PUBLISHED receipt with post ID."""
        publisher = LinkedInPublisher(mode="live")
        publisher.access_token = "test_token"
        publisher.author_urn = "urn:li:person:12345"

        mock_response = MagicMock()
        mock_response.status_code = 201
        mock_response.json.return_value = {
            "id": "urn:li:share:abc123",
            "urn": "urn:li:share:abc123",
        }

        with patch("httpx.AsyncClient.post", new_callable=AsyncMock) as mock_post:
            mock_post.return_value = mock_response

            receipt = await publisher.publish(sample_draft_linkedin)

        assert receipt.status == PublishStatus.PUBLISHED
        assert receipt.external_id == "urn:li:share:abc123"
        assert (
            receipt.external_url
            == "https://www.linkedin.com/feed/update/urn:li:share:abc123/"
        )
        assert receipt.error is None
        assert receipt.raw_response.get("id") == "urn:li:share:abc123"

    @pytest.mark.asyncio
    async def test_publish_live_401_unauthorized(self, sample_draft_linkedin):
        """Live mode: HTTP 401 returns FAILED receipt with auth error."""
        publisher = LinkedInPublisher(mode="live")
        publisher.access_token = "bad_token"
        publisher.author_urn = "urn:li:person:12345"

        mock_response = MagicMock()
        mock_response.status_code = 401
        mock_response.text = '{"error": "Invalid token"}'

        with patch("httpx.AsyncClient.post", new_callable=AsyncMock) as mock_post:
            mock_post.return_value = mock_response

            receipt = await publisher.publish(sample_draft_linkedin)

        assert receipt.status == PublishStatus.FAILED
        assert receipt.error is not None
        assert "401" in receipt.error
        assert "auth failed" in receipt.error.lower()

    @pytest.mark.asyncio
    async def test_publish_live_429_rate_limited(self, sample_draft_linkedin):
        """Live mode: HTTP 429 returns FAILED receipt with rate limit error."""
        publisher = LinkedInPublisher(mode="live")
        publisher.access_token = "test_token"
        publisher.author_urn = "urn:li:person:12345"

        mock_response = MagicMock()
        mock_response.status_code = 429
        mock_response.text = '{"error": "Rate limited"}'

        with patch("httpx.AsyncClient.post", new_callable=AsyncMock) as mock_post:
            mock_post.return_value = mock_response

            receipt = await publisher.publish(sample_draft_linkedin)

        assert receipt.status == PublishStatus.FAILED
        assert receipt.error is not None
        assert "429" in receipt.error
        assert "rate limited" in receipt.error.lower()

    @pytest.mark.asyncio
    async def test_publish_live_timeout(self, sample_draft_linkedin):
        """Live mode: timeout returns FAILED receipt."""
        publisher = LinkedInPublisher(mode="live")
        publisher.access_token = "test_token"
        publisher.author_urn = "urn:li:person:12345"

        import httpx

        with patch("httpx.AsyncClient.post", new_callable=AsyncMock) as mock_post:
            mock_post.side_effect = httpx.TimeoutException("Request timed out")

            receipt = await publisher.publish(sample_draft_linkedin)

        assert receipt.status == PublishStatus.FAILED
        assert receipt.error is not None
        assert "timeout" in receipt.error.lower()

    @pytest.mark.asyncio
    async def test_verify_live_success(self, sample_draft_linkedin):
        """verify() in live mode: HTTP 200 returns True."""
        publisher = LinkedInPublisher(mode="live")
        publisher.access_token = "test_token"
        publisher.author_urn = "urn:li:person:12345"

        from src.publishers.base import PublishReceipt as BasePublishReceipt

        receipt = BasePublishReceipt(
            draft_id=sample_draft_linkedin.id,
            platform="linkedin",
            status=PublishStatus.PUBLISHED,
            external_id="urn:li:share:abc123",
            external_url="https://www.linkedin.com/feed/update/urn:li:share:abc123/",
        )

        mock_response = MagicMock()
        mock_response.status_code = 200

        with patch("httpx.AsyncClient.get", new_callable=AsyncMock) as mock_get:
            mock_get.return_value = mock_response

            verified = await publisher.verify(receipt)

        assert verified is True

    @pytest.mark.asyncio
    async def test_verify_live_failure(self, sample_draft_linkedin):
        """verify() in live mode: HTTP 404 returns False."""
        publisher = LinkedInPublisher(mode="live")

        from src.publishers.base import PublishReceipt as BasePublishReceipt

        receipt = BasePublishReceipt(
            draft_id=sample_draft_linkedin.id,
            platform="linkedin",
            status=PublishStatus.PUBLISHED,
            external_id="urn:li:share:abc123",
            external_url="https://www.linkedin.com/feed/update/urn:li:share:abc123/",
        )

        mock_response = MagicMock()
        mock_response.status_code = 404

        with patch("httpx.AsyncClient.get", new_callable=AsyncMock) as mock_get:
            mock_get.return_value = mock_response

            verified = await publisher.verify(receipt)

        assert verified is False


class TestXPublisherLocalQueue:
    """Tests for XPublisher in local_queue mode."""

    @pytest.mark.asyncio
    async def test_publish_local_queue_creates_file(self, sample_draft_x, temp_outbox):
        """local_queue mode writes JSON to outbox and returns QUEUED receipt."""
        publisher = XPublisher(mode="local_queue")
        publisher.outbox_dir = temp_outbox

        receipt = await publisher.publish(sample_draft_x)

        assert receipt.status == PublishStatus.QUEUED
        assert receipt.draft_id == sample_draft_x.id
        assert receipt.platform == "x"
        assert receipt.external_id is not None
        assert receipt.external_id.startswith("queued:")
        assert receipt.external_url is not None
        assert receipt.external_url.startswith("file://")
        assert receipt.error is None
        assert "outbox_file" in receipt.raw_response
        assert receipt.raw_response.get("tweet_count") == 4

        # Verify file was created
        filename = receipt.external_id.replace("queued:", "")
        filepath = temp_outbox / filename
        assert filepath.exists()

        # Verify file content (read in thread to avoid blocking)
        import asyncio

        data = await asyncio.to_thread(json.loads, filepath.read_text())
        assert data["draft_id"] == sample_draft_x.id
        assert data["platform"] == "x"
        assert data["total_tweets"] == 4
        assert len(data["tweets"]) == 4
        assert data["mode"] == "local_queue"

    @pytest.mark.asyncio
    async def test_verify_local_queue_file_exists(self, sample_draft_x, temp_outbox):
        """verify() returns True for existing outbox file."""
        publisher = XPublisher(mode="local_queue")
        publisher.outbox_dir = temp_outbox

        receipt = await publisher.publish(sample_draft_x)
        verified = await publisher.verify(receipt)

        assert verified is True


class TestXPublisherLiveMode:
    """Tests for XPublisher in live mode (mocked HTTP)."""

    @pytest.mark.asyncio
    async def test_publish_live_success_thread(self, sample_draft_x):
        """Live mode: successful thread posting returns PUBLISHED receipt with all tweet IDs."""
        publisher = XPublisher(mode="live")
        publisher.bearer_token = "test_bearer_token"

        # Mock responses for each tweet in thread
        mock_responses = []
        for i in range(4):
            mock_resp = MagicMock()
            mock_resp.status_code = 201
            mock_resp.json.return_value = {"data": {"id": f"tweet_id_{i}"}}
            mock_responses.append(mock_resp)

        with patch("httpx.AsyncClient.post", new_callable=AsyncMock) as mock_post:
            mock_post.side_effect = mock_responses

            receipt = await publisher.publish(sample_draft_x)

        assert receipt.status == PublishStatus.PUBLISHED
        assert receipt.external_id == "tweet_id_0"  # First tweet ID
        assert receipt.external_url == "https://x.com/user/status/tweet_id_0"
        assert receipt.raw_response.get("tweet_ids") == [
            "tweet_id_0",
            "tweet_id_1",
            "tweet_id_2",
            "tweet_id_3",
        ]
        assert receipt.raw_response.get("thread_length") == 4

    @pytest.mark.asyncio
    async def test_publish_live_401_unauthorized(self, sample_draft_x):
        """Live mode: HTTP 401 on first tweet returns FAILED receipt."""
        publisher = XPublisher(mode="live")
        publisher.bearer_token = "bad_token"

        mock_response = MagicMock()
        mock_response.status_code = 401
        mock_response.text = '{"error": "Unauthorized"}'

        with patch("httpx.AsyncClient.post", new_callable=AsyncMock) as mock_post:
            mock_post.return_value = mock_response

            receipt = await publisher.publish(sample_draft_x)

        assert receipt.status == PublishStatus.FAILED
        assert receipt.error is not None
        assert "401" in receipt.error
        assert "auth failed" in receipt.error.lower()

    @pytest.mark.asyncio
    async def test_publish_live_429_rate_limited(self, sample_draft_x):
        """Live mode: HTTP 429 returns FAILED receipt."""
        publisher = XPublisher(mode="live")
        publisher.bearer_token = "test_token"

        mock_response = MagicMock()
        mock_response.status_code = 429
        mock_response.text = '{"error": "Too Many Requests"}'

        with patch("httpx.AsyncClient.post", new_callable=AsyncMock) as mock_post:
            mock_post.return_value = mock_response

            receipt = await publisher.publish(sample_draft_x)

        assert receipt.status == PublishStatus.FAILED
        assert receipt.error is not None
        assert "429" in receipt.error
        assert "rate limited" in receipt.error.lower()

    @pytest.mark.asyncio
    async def test_publish_live_partial_failure(self, sample_draft_x):
        """Live mode: failure on 2nd tweet returns FAILED with partial tweet_ids."""
        publisher = XPublisher(mode="live")
        publisher.bearer_token = "test_token"

        # First tweet succeeds, second fails
        mock_resp1 = MagicMock()
        mock_resp1.status_code = 201
        mock_resp1.json.return_value = {"data": {"id": "tweet_id_0"}}

        mock_resp2 = MagicMock()
        mock_resp2.status_code = 500
        mock_resp2.text = '{"error": "Internal server error"}'

        with patch("httpx.AsyncClient.post", new_callable=AsyncMock) as mock_post:
            mock_post.side_effect = [mock_resp1, mock_resp2]

            receipt = await publisher.publish(sample_draft_x)

        assert receipt.status == PublishStatus.FAILED
        assert receipt.error is not None
        assert "tweet 2" in receipt.error.lower()
        assert receipt.raw_response.get("tweet_ids") == ["tweet_id_0"]
        assert receipt.raw_response.get("partial") is True

    @pytest.mark.asyncio
    async def test_verify_live_success(self, sample_draft_x):
        """verify() in live mode: HTTP 200 returns True."""
        publisher = XPublisher(mode="live")

        from src.publishers.base import PublishReceipt as BasePublishReceipt

        receipt = BasePublishReceipt(
            draft_id=sample_draft_x.id,
            platform="x",
            status=PublishStatus.PUBLISHED,
            external_id="tweet_id_0",
            external_url="https://x.com/user/status/tweet_id_0",
        )

        mock_response = MagicMock()
        mock_response.status_code = 200

        with patch("httpx.AsyncClient.get", new_callable=AsyncMock) as mock_get:
            mock_get.return_value = mock_response

            verified = await publisher.verify(receipt)

        assert verified is True


class TestPublisherNode:
    """Tests for the publisher_node workflow integration."""

    def setup_method(self):
        """Reset global LLM client before each test."""
        reset_llm_client()
        init_db()

    @pytest.mark.asyncio
    async def test_publisher_node_dry_run_uses_local_queue(self, sample_draft_linkedin):
        """publisher_node in dry-run mode uses local_queue (no network calls)."""
        brief = TrendBrief.create(
            title="Test Trend",
            summary="Test summary",
            source_url="https://example.com/test",
            source_platform="blog",
        )
        plan = ContentPlan(
            trend_brief=brief,
            angle="Test angle",
            target_platforms=[Platform.LINKEDIN],
            key_points=["Point 1"],
            priority=5,
        )

        # Create critique result that passed
        critique = CritiqueResult(
            draft_id=sample_draft_linkedin.id,
            passed=True,
            issues=[],
            score_breakdown={
                "grounding": 1.0,
                "fluff": 1.0,
                "length": 1.0,
                "tone": 1.0,
                "factuality": 1.0,
            },
            retry_count=0,
            feedback_summary="All checks passed",
        )

        state = EngineState(
            content_plan=plan,
            draft_assets=[sample_draft_linkedin],
            critique_result=critique,
            errors=["DRY_RUN"],
        )

        result_state = await publisher_node(state)

        assert result_state.current_node == "verifier"
        assert len(result_state.publish_receipts) == 1
        receipt = result_state.publish_receipts[0]
        assert receipt.raw_response.get("publisher_mode") == "local_queue"
        assert receipt.raw_response.get("status") == "queued"

    @pytest.mark.asyncio
    async def test_publisher_node_rejects_failed_critique(self, sample_draft_linkedin):
        """publisher_node never publishes when critique_passed=False."""
        brief = TrendBrief.create(
            title="Test Trend",
            summary="Test summary",
            source_url="https://example.com/test",
            source_platform="blog",
        )
        plan = ContentPlan(
            trend_brief=brief,
            angle="Test angle",
            target_platforms=[Platform.LINKEDIN],
            key_points=["Point 1"],
            priority=5,
        )

        # Create critique result that FAILED
        critique = CritiqueResult(
            draft_id=sample_draft_linkedin.id,
            passed=False,
            issues=["Fluff detected", "Too many hashtags"],
            score_breakdown={
                "grounding": 1.0,
                "fluff": 0.3,
                "length": 1.0,
                "tone": 1.0,
                "factuality": 1.0,
            },
            retry_count=0,
            feedback_summary="Remove fluff and hashtags",
        )

        state = EngineState(
            content_plan=plan,
            draft_assets=[sample_draft_linkedin],
            critique_result=critique,
            errors=[],  # Live mode
        )

        result_state = await publisher_node(state)

        assert result_state.current_node == "ERROR"
        assert "Cannot publish: critique failed" in result_state.errors[0]
        assert len(result_state.publish_receipts) == 0

    @pytest.mark.asyncio
    async def test_publisher_node_rejects_failed_critique_no_retries_left(
        self, sample_draft_linkedin
    ):
        """publisher_node never publishes when critique failed after max retries."""
        brief = TrendBrief.create(
            title="Test Trend",
            summary="Test summary",
            source_url="https://example.com/test",
            source_platform="blog",
        )
        plan = ContentPlan(
            trend_brief=brief,
            angle="Test angle",
            target_platforms=[Platform.LINKEDIN],
            key_points=["Point 1"],
            priority=5,
        )

        # Create critique result that FAILED after max retries
        critique = CritiqueResult(
            draft_id=sample_draft_linkedin.id,
            passed=False,
            issues=["Persistent issues"],
            score_breakdown={
                "grounding": 1.0,
                "fluff": 0.3,
                "length": 1.0,
                "tone": 1.0,
                "factuality": 1.0,
            },
            retry_count=2,
            feedback_summary="Max retries reached",
        )

        state = EngineState(
            content_plan=plan,
            draft_assets=[sample_draft_linkedin],
            critique_result=critique,
            retry_count=2,
            errors=[],  # Live mode
        )

        result_state = await publisher_node(state)

        assert result_state.current_node == "ERROR"
        assert (
            "Cannot publish: critique failed after max retries"
            in result_state.errors[0]
        )
        assert len(result_state.publish_receipts) == 0

    @pytest.mark.asyncio
    async def test_publisher_node_publishes_passed_critique(
        self, sample_draft_linkedin
    ):
        """publisher_node publishes when critique_passed=True."""
        brief = TrendBrief.create(
            title="Test Trend",
            summary="Test summary",
            source_url="https://example.com/test",
            source_platform="blog",
        )
        plan = ContentPlan(
            trend_brief=brief,
            angle="Test angle",
            target_platforms=[Platform.LINKEDIN],
            key_points=["Point 1"],
            priority=5,
        )

        critique = CritiqueResult(
            draft_id=sample_draft_linkedin.id,
            passed=True,
            issues=[],
            score_breakdown={
                "grounding": 1.0,
                "fluff": 1.0,
                "length": 1.0,
                "tone": 1.0,
                "factuality": 1.0,
            },
            retry_count=0,
            feedback_summary="All checks passed",
        )

        state = EngineState(
            content_plan=plan,
            draft_assets=[sample_draft_linkedin],
            critique_result=critique,
            errors=[],  # Live mode (will use local_queue since no creds)
        )

        result_state = await publisher_node(state)

        assert result_state.current_node == "verifier"
        assert len(result_state.publish_receipts) == 1
        receipt = result_state.publish_receipts[0]
        assert receipt.draft_id == sample_draft_linkedin.id


class TestCreatorRetryChecklist:
    """Tests that creator.py retry prompt includes anti-slop violation checklist."""

    def setup_method(self):
        """Reset global LLM client before each test."""
        reset_llm_client()
        init_db()

    @pytest.mark.asyncio
    async def test_creator_retry_includes_checklist_for_hashtag_violation(
        self, monkeypatch
    ):
        """Retry prompt includes checklist item for hashtag stuffing."""
        from src.nodes.creator import _build_retry_checklist

        # Test the checklist builder directly
        feedback = "Hashtag stuffing on LinkedIn: 5 (max 3 allowed)"
        checklist = _build_retry_checklist(feedback)

        assert "hashtag" in checklist.lower()
        assert "LinkedIn" in checklist
        assert "≤3" in checklist or "max 3" in checklist
        assert "MANDATORY RETRY CHECKLIST" in checklist

    @pytest.mark.asyncio
    async def test_creator_retry_includes_checklist_for_emoji_violation(self):
        """Retry prompt includes checklist item for excessive emojis."""
        from src.nodes.creator import _build_retry_checklist

        feedback = "Too many emojis on X: 3 (max 1 allowed)"
        checklist = _build_retry_checklist(feedback)

        assert "emoji" in checklist.lower()
        assert "X" in checklist
        assert "≤1" in checklist or "max 1" in checklist

    @pytest.mark.asyncio
    async def test_creator_retry_includes_checklist_for_broetry_violation(self):
        """Retry prompt includes checklist item for broetry cadence."""
        from src.nodes.creator import _build_retry_checklist

        feedback = "Broetry cadence detected: >60% of lines are single short sentences <60 chars"
        checklist = _build_retry_checklist(feedback)

        assert "broetry" in checklist.lower()
        assert "60%" in checklist

    @pytest.mark.asyncio
    async def test_creator_retry_includes_checklist_for_missing_anchor(self):
        """Retry prompt includes checklist item for missing concrete anchor."""
        from src.nodes.creator import _build_retry_checklist

        feedback = "Missing concrete anchor: no specific number/metric, tool/library name, or URL found"
        checklist = _build_retry_checklist(feedback)

        assert "concrete anchor" in checklist.lower()
        assert "TrendBrief" in checklist

    @pytest.mark.asyncio
    async def test_creator_retry_includes_checklist_for_hallucination(self):
        """Retry prompt includes checklist item for hallucination/fabrication."""
        from src.nodes.creator import _build_retry_checklist

        feedback = "Hallucinated GitHub URL not in TrendBrief: github.com/fake/repo"
        checklist = _build_retry_checklist(feedback)

        assert "HALLUCINATION" in checklist or "hallucinat" in checklist.lower()
        assert "TrendBrief" in checklist

    @pytest.mark.asyncio
    async def test_creator_retry_includes_checklist_for_char_limit(self):
        """Retry prompt includes checklist item for character limit violations."""
        from src.nodes.creator import _build_retry_checklist

        feedback = "Text exceeds 280 char limit for x: 312 chars"
        checklist = _build_retry_checklist(feedback)

        assert (
            "character limit" in checklist.lower() or "char limit" in checklist.lower()
        )
        assert "280" in checklist or "3000" in checklist

    @pytest.mark.asyncio
    async def test_creator_retry_includes_checklist_for_fluff(self):
        """Retry prompt includes checklist item for marketing fluff."""
        from src.nodes.creator import _build_retry_checklist

        feedback = "Fluff detected: 'game-changer' and 'unlock the power'"
        checklist = _build_retry_checklist(feedback)

        assert "fluff" in checklist.lower() or "buzzword" in checklist.lower()

    @pytest.mark.asyncio
    async def test_creator_retry_includes_checklist_for_tone(self):
        """Retry prompt includes checklist item for tone violations."""
        from src.nodes.creator import _build_retry_checklist

        feedback = "Tone is too marketing-like, needs more engineering depth"
        checklist = _build_retry_checklist(feedback)

        assert "tone" in checklist.lower()

    @pytest.mark.asyncio
    async def test_creator_node_passes_checklist_to_llm_on_retry(self, monkeypatch):
        """Full integration: creator_node includes checklist in LLM prompt on retry."""
        from src.nodes.creator import creator_node

        brief = TrendBrief.create(
            title="Test Trend",
            summary="Test summary with LangGraph and benchmarks at https://github.com/test/repo",
            source_url="https://example.com/test",
            source_platform="blog",
        )
        plan = ContentPlan(
            trend_brief=brief,
            angle="Test angle",
            target_platforms=[Platform.LINKEDIN],
            key_points=["Point 1"],
            priority=5,
        )

        # Create a draft with critique feedback (retry scenario)
        rejected_draft = DraftAsset(
            content_plan_id=brief.content_hash,
            platform=Platform.LINKEDIN,
            content_type=ContentType.LINKEDIN_POST,
            text="Previous draft with fluff and too many hashtags #one #two #three #four #five",
            character_count=80,
            version=1,
            critique_feedback="Hashtag stuffing on LinkedIn: 5 (max 3 allowed); Fluff detected: 'game-changer'",
        )

        state = EngineState(
            content_plan=plan,
            errors=[],  # Live mode
            retry_count=1,
            current_draft=rejected_draft,
        )

        # Mock LLM response
        mock_response = {
            "drafts": [
                {
                    "platform": "linkedin",
                    "content_type": "linkedin_post",
                    "text": "Fixed draft with proper hashtags #LangGraph #AI and no fluff. Benchmarks: 500+ req/s. Source: https://github.com/test/repo",
                    "media_paths": [],
                    "character_count": 200,
                }
            ]
        }

        with patch("src.nodes.creator.get_llm_client") as mock_get_client:
            mock_client = AsyncMock()
            mock_client.acall_reason.return_value = json.dumps(mock_response)
            mock_get_client.return_value = mock_client

            result_state = await creator_node(state)

        # Verify LLM was called
        mock_client.acall_reason.assert_called_once()
        call_kwargs = mock_client.acall_reason.call_args.kwargs
        messages = call_kwargs["messages"]
        user_message = messages[1]["content"]

        # Verify checklist is in the prompt
        assert "MANDATORY RETRY CHECKLIST" in user_message
        assert "Hashtag" in user_message
        assert "≤3" in user_message or "max 3" in user_message
        assert "fluff" in user_message.lower() or "buzzword" in user_message.lower()
        assert "RETRY REWRITE RULE" in user_message

        # Verify result is version 2
        assert result_state.draft_assets[0].version == 2
        assert (
            result_state.draft_assets[0].critique_feedback
            == rejected_draft.critique_feedback
        )


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
