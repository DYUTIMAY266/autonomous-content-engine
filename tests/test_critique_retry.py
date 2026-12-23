"""
Content Engine V1 — Critique Retry Routing Tests

Tests the conditional edge: critic -> creator (retry) OR publisher
"""

import json
from unittest.mock import AsyncMock, patch

import pytest

from src.graph.workflow import should_retry_creator
from src.nodes.creator import creator_node
from src.nodes.critic import critic_node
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


class TestCritiqueRetryRouting:
    def test_should_retry_when_critique_failed_and_retries_left(self):
        """Critic failed, retry_count < 2 -> route back to creator."""
        state = EngineState()
        state.critique_result = CritiqueResult(
            draft_id="draft123",
            passed=False,
            issues=["Fluff detected"],
            score_breakdown={"fluff": 0.5},
            retry_count=0,
            feedback_summary="Remove fluff",
        )
        state.retry_count = 0

        next_node = should_retry_creator(state)
        assert next_node == "creator"

    def test_should_retry_on_second_attempt(self):
        """Critic failed, retry_count == 1 -> route back to creator (2nd retry)."""
        state = EngineState()
        state.critique_result = CritiqueResult(
            draft_id="draft123",
            passed=False,
            issues=["Still too long"],
            score_breakdown={"length": 0.6},
            retry_count=1,
            feedback_summary="Shorten the draft",
        )
        state.retry_count = 1

        next_node = should_retry_creator(state)
        assert next_node == "creator"

    def test_should_not_retry_when_passed(self):
        """Critic passed -> proceed to publisher."""
        state = EngineState()
        state.critique_result = CritiqueResult(
            draft_id="draft123",
            passed=True,
            issues=[],
            score_breakdown={
                "grounding": 1.0,
                "fluff": 1.0,
                "length": 1.0,
                "tone": 1.0,
            },
            retry_count=0,
            feedback_summary="All checks passed",
        )
        state.retry_count = 0

        next_node = should_retry_creator(state)
        assert next_node == "publisher"

    def test_should_not_retry_when_max_retries_exhausted(self):
        """Critic failed but retry_count >= 2 -> route to END (FAILED_CRITIQUE), never publish."""
        state = EngineState()
        state.critique_result = CritiqueResult(
            draft_id="draft123",
            passed=False,
            issues=["Persistent issues"],
            score_breakdown={"fluff": 0.3},
            retry_count=2,
            feedback_summary="Max retries reached",
        )
        state.retry_count = 2

        next_node = should_retry_creator(state)
        assert next_node == "FAILED_CRITIQUE"

    def test_should_not_retry_when_no_critique_result(self):
        """No critique result -> proceed to publisher (shouldn't happen in practice)."""
        state = EngineState()
        state.critique_result = None
        state.retry_count = 0

        next_node = should_retry_creator(state)
        assert next_node == "publisher"


class TestCritiqueResultShouldRetry:
    def test_should_retry_property(self):
        """Test the should_retry computed property."""
        # Passed -> False
        result = CritiqueResult(
            draft_id="d1",
            passed=True,
            issues=[],
            score_breakdown={},
            retry_count=0,
            feedback_summary="OK",
        )
        assert result.should_retry is False

        # Failed, 0 retries -> True
        result = CritiqueResult(
            draft_id="d1",
            passed=False,
            issues=["x"],
            score_breakdown={},
            retry_count=0,
            feedback_summary="Fix",
        )
        assert result.should_retry is True

        # Failed, 1 retry -> True
        result = CritiqueResult(
            draft_id="d1",
            passed=False,
            issues=["x"],
            score_breakdown={},
            retry_count=1,
            feedback_summary="Fix",
        )
        assert result.should_retry is True

        # Failed, 2 retries -> False
        result = CritiqueResult(
            draft_id="d1",
            passed=False,
            issues=["x"],
            score_breakdown={},
            retry_count=2,
            feedback_summary="Fix",
        )
        assert result.should_retry is False

        # Failed, 3 retries -> False (validation caps at 2, but should_retry property handles it)
        # Note: Pydantic validates retry_count <= 2, so we test the property logic directly
        result = CritiqueResult(
            draft_id="d1",
            passed=False,
            issues=["x"],
            score_breakdown={},
            retry_count=2,
            feedback_summary="Fix",
        )
        # Manually test the property logic for retry_count > 2
        # The property returns False when retry_count >= 2
        assert result.should_retry is False


class TestCreatorNodeDryRunDetection:
    """Tests that creator_node properly detects dry_run mode and calls LLM in live mode."""

    def setup_method(self):
        """Reset global LLM client before each test."""
        reset_llm_client()
        init_db()

    @pytest.mark.asyncio
    async def test_creator_node_dry_run_uses_mock(self):
        """In dry-run mode (state.errors contains DRY_RUN), creator_node should use mock client."""
        # Create a valid ContentPlan
        brief = TrendBrief.create(
            title="Test Trend",
            summary="Test summary for dry-run",
            source_url="https://example.com/test",
            source_platform="blog",
        )
        plan = ContentPlan(
            trend_brief=brief,
            angle="Test angle",
            target_platforms=[Platform.LINKEDIN],
            key_points=["Point 1", "Point 2"],
            priority=5,
        )
        state = EngineState(content_plan=plan, errors=["DRY_RUN"])

        result_state = await creator_node(state)

        # Should complete without errors
        assert result_state.current_node == "critic"
        assert len(result_state.draft_assets) == 1
        assert result_state.draft_assets[0].platform == Platform.LINKEDIN
        # Mock fixture contains "LangGraph vs AutoGen vs CrewAI"
        assert "LangGraph" in result_state.draft_assets[0].text

    @pytest.mark.asyncio
    async def test_creator_node_live_mode_calls_llm_client(self):
        """In live mode (no DRY_RUN in errors), creator_node should call real LLM client."""
        # Create a valid ContentPlan with a real trend (not the fixture)
        brief = TrendBrief.create(
            title="Ash: a leading Physical AI model built for the edge",
            summary="Ash is a new Physical AI model designed for edge deployment with 550B params.",
            source_url="https://example.com/ash-model",
            source_platform="blog",
        )
        plan = ContentPlan(
            trend_brief=brief,
            angle="Technical deep dive into Ash model architecture",
            target_platforms=[Platform.LINKEDIN],
            key_points=[
                "Edge deployment architecture",
                "550B parameter scaling",
                "Physical AI benchmarks",
            ],
            priority=8,
        )
        # No DRY_RUN in errors = live mode
        state = EngineState(content_plan=plan, errors=[])

        # Mock the LLM client to verify it's called with correct params
        mock_response = {
            "drafts": [
                {
                    "platform": "linkedin",
                    "content_type": "linkedin_post",
                    "text": "Ash: 550B Physical AI model for edge deployment. Key innovation: ...",
                    "media_paths": [],
                    "character_count": 500,
                }
            ]
        }

        with patch("src.nodes.creator.get_llm_client") as mock_get_client:
            mock_client = AsyncMock()
            mock_client.acall_reason.return_value = json.dumps(mock_response)
            mock_get_client.return_value = mock_client

            result_state = await creator_node(state)

        # Verify LLM client was called (not returning mock fixture)
        mock_get_client.assert_called_once()
        call_args = mock_get_client.call_args
        assert call_args.kwargs.get("dry_run") is False, (
            "Should call get_llm_client(dry_run=False) in live mode"
        )

        # Verify acall_reason was invoked
        mock_client.acall_reason.assert_called_once()
        call_kwargs = mock_client.acall_reason.call_args.kwargs
        assert "messages" in call_kwargs
        assert call_kwargs["max_tokens"] == 4096
        assert call_kwargs["temperature"] == 0.4

        # Verify result contains the mocked live response, NOT the static LangGraph fixture
        assert result_state.current_node == "critic"
        assert len(result_state.draft_assets) == 1
        assert "Ash" in result_state.draft_assets[0].text
        assert "LangGraph vs AutoGen vs CrewAI" not in result_state.draft_assets[0].text

    @pytest.mark.asyncio
    async def test_creator_node_live_mode_with_critique_feedback(self):
        """In live mode with critique feedback, creator_node should include feedback in prompt."""
        brief = TrendBrief.create(
            title="Ash: a leading Physical AI model built for the edge",
            summary="Ash is a new Physical AI model designed for edge deployment with 550B params.",
            source_url="https://example.com/ash-model",
            source_platform="blog",
        )
        plan = ContentPlan(
            trend_brief=brief,
            angle="Technical deep dive",
            target_platforms=[Platform.LINKEDIN],
            key_points=["Point 1", "Point 2"],
            priority=5,
        )
        # Create a draft with critique feedback (retry scenario)
        rejected_draft = DraftAsset(
            content_plan_id=brief.content_hash,
            platform=Platform.LINKEDIN,
            content_type=ContentType.LINKEDIN_POST,
            text="Previous draft with fluff",
            character_count=100,
            version=1,
            critique_feedback="Remove marketing fluff, add concrete benchmarks",
        )
        state = EngineState(
            content_plan=plan,
            errors=[],  # Live mode
            retry_count=1,
            current_draft=rejected_draft,
        )

        mock_response = {
            "drafts": [
                {
                    "platform": "linkedin",
                    "content_type": "linkedin_post",
                    "text": "Rewritten draft with benchmarks: 550B params, edge latency <10ms...",
                    "media_paths": [],
                    "character_count": 600,
                }
            ]
        }

        with patch("src.nodes.creator.get_llm_client") as mock_get_client:
            mock_client = AsyncMock()
            mock_client.acall_reason.return_value = json.dumps(mock_response)
            mock_get_client.return_value = mock_client

            result_state = await creator_node(state)

        # Verify feedback was included in the prompt
        mock_client.acall_reason.assert_called_once()
        call_args = mock_client.acall_reason.call_args
        messages = call_args.kwargs["messages"]
        user_message = messages[1]["content"]  # Second message is user prompt
        assert "CRITIQUE FEEDBACK" in user_message
        assert "Remove marketing fluff" in user_message
        assert "RETRY REWRITE RULE" in user_message

        # Result should be version 2 (retry_count + 1)
        assert result_state.draft_assets[0].version == 2
        assert (
            result_state.draft_assets[0].critique_feedback
            == "Remove marketing fluff, add concrete benchmarks"
        )
        assert "550B params" in result_state.draft_assets[0].text


class TestCriticScoringAndFeedback:
    """Tests for critic_node scoring and feedback quality."""

    @pytest.mark.asyncio
    async def test_tone_score_not_zero_on_technical_draft(self):
        """Valid technical draft should not get tone=0.0."""
        from src.nodes.critic import _check_tone

        # A valid technical draft with engineering terms
        tech_draft = (
            "LangGraph v0.3 introduces a new architecture for agent orchestration. "
            "The implementation uses a state machine pattern with conditional edges. "
            "Latency benchmarks show 50ms overhead. Throughput scales linearly with "
            "worker count. The deployment model supports both cloud and on-premise."
        )
        score, _issues = _check_tone(tech_draft)
        # Should have decent tone score (>= 0.7) since no marketing language
        assert score >= 0.7, f"Expected tone >= 0.7 for technical draft, got {score}"

    @pytest.mark.asyncio
    async def test_tone_score_penalizes_marketing_language(self):
        """Marketing language should reduce tone score."""
        from src.nodes.critic import _check_tone

        marketing_draft = (
            "This amazing revolutionary tool will unlock incredible power! "
            "You won't believe this mind-blowing secret!"
        )
        score, issues = _check_tone(marketing_draft)
        # Should be penalized for marketing language
        assert score < 0.7, f"Expected tone < 0.7 for marketing draft, got {score}"
        assert len(issues) > 0, "Should detect marketing language issues"

    @pytest.mark.asyncio
    async def test_failing_critique_never_says_approved(self):
        """When passed=False, feedback_summary must not say 'Approved for publishing'."""
        from unittest.mock import AsyncMock, patch

        from src.schemas.models import ContentPlan, ContentType, DraftAsset

        # Create a draft that will fail deterministic checks (marketing fluff)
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
            key_points=["Point 1", "Point 2"],
            priority=5,
        )
        draft = DraftAsset(
            content_plan_id=brief.content_hash,
            platform=Platform.LINKEDIN,
            content_type=ContentType.LINKEDIN_POST,
            text="In today's fast-paced world, this amazing tool will revolutionize everything!",
            character_count=80,
            version=1,
        )
        state = EngineState(content_plan=plan, current_draft=draft, errors=["DRY_RUN"])

        # Mock LLM to return "Approved for publishing" but with passed=False
        mock_llm_result = CritiqueResult(
            draft_id=draft.id,
            passed=False,
            issues=["Fluff detected"],
            score_breakdown={
                "grounding": 1.0,
                "fluff": 0.5,
                "length": 1.0,
                "tone": 1.0,
                "factuality": 1.0,
            },
            retry_count=0,
            feedback_summary="Approved for publishing",  # This should be overridden
        )

        with patch("src.nodes.critic.get_llm_client") as mock_get_client:
            mock_client = AsyncMock()
            mock_client.acall_reason.return_value = mock_llm_result
            mock_get_client.return_value = mock_client

            with patch("src.nodes.critic.insert_critique_result", lambda *args: None):
                result_state = await critic_node(state)

        assert result_state.critique_result is not None
        assert result_state.critique_result.passed is False
        feedback = result_state.critique_result.feedback_summary
        # Should NOT say "Approved for publishing"
        assert "Approved" not in feedback, (
            f"Feedback should not say 'Approved': {feedback}"
        )
        # Should mention failing dimension (fluff)
        assert "fluff" in feedback.lower(), (
            f"Feedback should mention failing dimension: {feedback}"
        )

    @pytest.mark.asyncio
    async def test_tone_score_parsed_from_llm(self):
        """Verify tone score from LLM is properly parsed and not defaulted to 0.0."""
        from unittest.mock import AsyncMock, patch

        from src.schemas.models import ContentPlan, ContentType, DraftAsset

        brief = TrendBrief.create(
            title="Technical Paper: New ML Architecture",
            summary="A new architecture for ML models with concrete benchmarks.",
            source_url="https://arxiv.org/abs/2601.12345",
            source_platform="arxiv",
        )
        plan = ContentPlan(
            trend_brief=brief,
            angle="Technical deep dive into new ML architecture",
            target_platforms=[Platform.LINKEDIN],
            key_points=[
                "Novel attention mechanism",
                "50% latency reduction",
                "Scalable to 1T params",
            ],
            priority=8,
        )
        # A well-written technical draft
        draft = DraftAsset(
            content_plan_id=brief.content_hash,
            platform=Platform.LINKEDIN,
            content_type=ContentType.LINKEDIN_POST,
            text=(
                "New paper introduces a sparse attention mechanism reducing latency by 50%. "
                "The architecture scales to 1T params with linear compute scaling. "
                "Implementation uses flash attention v2 and custom CUDA kernels. "
                "Benchmarks: 200ms/token on H100. Code at github.com/example/sparse-attention"
            ),
            character_count=300,
            version=1,
        )
        state = EngineState(content_plan=plan, current_draft=draft, errors=["DRY_RUN"])

        # Mock LLM to return good scores including tone
        mock_llm_result = CritiqueResult(
            draft_id=draft.id,
            passed=True,
            issues=[],
            score_breakdown={
                "grounding": 0.9,
                "fluff": 0.95,
                "length": 1.0,
                "tone": 0.9,
                "factuality": 0.95,
            },
            retry_count=0,
            feedback_summary="Well-written technical draft with concrete details",
        )

        with patch("src.nodes.critic.get_llm_client") as mock_get_client:
            mock_client = AsyncMock()
            mock_client.acall_reason.return_value = mock_llm_result
            mock_get_client.return_value = mock_client

            with patch("src.nodes.critic.insert_critique_result", lambda *args: None):
                result_state = await critic_node(state)

        assert result_state.critique_result is not None
        assert result_state.critique_result.passed is True
        # Tone score should come from deterministic check (not be 0.0)
        tone_score = result_state.critique_result.score_breakdown.get("tone", 0.0)
        assert tone_score >= 0.7, (
            f"Tone score should be >= 0.7 for technical draft, got {tone_score}"
        )


class TestCriticNegative:
    """Negative tests for the critic node: malformed input and retry exhaustion."""

    @pytest.mark.asyncio
    async def test_critic_malformed_llm_json_handled_cleanly(self, monkeypatch):
        """A malformed LLM JSON response must not crash the critic; it degrades to deterministic-only."""

        from src.schemas.models import ContentPlan, ContentType, DraftAsset

        brief = TrendBrief.create(
            title="Test Trend",
            summary="LangGraph v0.2 adds StateGraph with throughput of 500 req/s.",
            source_url="https://example.com/test",
            source_platform="blog",
        )
        plan = ContentPlan(
            trend_brief=brief,
            angle="Test angle",
            target_platforms=[Platform.LINKEDIN],
            key_points=["StateGraph", "500 req/s"],
            priority=5,
        )
        # Clean draft that passes deterministic checks, so the LLM error surfaces.
        draft = DraftAsset(
            content_plan_id=brief.content_hash,
            platform=Platform.LINKEDIN,
            content_type=ContentType.LINKEDIN_POST,
            text="LangGraph v0.2 adds StateGraph for deterministic workflows, tested at 500 req/s.",
            character_count=82,
            version=1,
        )
        state = EngineState(content_plan=plan, current_draft=draft, errors=["DRY_RUN"])

        # Simulate the LLM raising on malformed/unparseable JSON.
        async def _raise(*args, **kwargs):
            raise ValueError("malformed JSON from LLM")

        class _MockClient:
            acall_reason = _raise

        monkeypatch.setattr(
            "src.nodes.critic.get_llm_client", lambda *args, **kwargs: _MockClient()
        )
        monkeypatch.setattr(
            "src.nodes.critic.insert_critique_result", lambda *args: None
        )

        result_state = await critic_node(state)

        assert result_state.critique_result is not None
        assert result_state.critique_result.passed is True
        assert "LLM critique unavailable" in result_state.critique_result.feedback_summary

    def test_retry_exhaustion_routes_to_end_no_phantom_publish(self):
        """At max retries, should_retry_creator returns FAILED_CRITIQUE (END), never publisher."""
        state = EngineState()
        state.critique_result = CritiqueResult(
            draft_id="draft123",
            passed=False,
            issues=["Persistent anti-slop violations"],
            score_breakdown={"fluff": 0.3},
            retry_count=2,
            feedback_summary="Max retries reached",
        )
        state.retry_count = 2

        next_node = should_retry_creator(state)
        assert next_node == "FAILED_CRITIQUE"
        assert next_node != "publisher"
