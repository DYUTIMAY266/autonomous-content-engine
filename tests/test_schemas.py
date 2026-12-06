"""
Content Engine V1 — Pydantic v2 Schema Tests
"""

import pytest
from pydantic import ValidationError

from src.schemas.models import (
    ContentPlan,
    ContentType,
    CritiqueResult,
    DraftAsset,
    EngineState,
    Platform,
    PublishReceipt,
    TrendBrief,
    VerificationReport,
)


class TestTrendBrief:
    def test_create_computes_hash(self):
        brief = TrendBrief.create(
            title="Test Title",
            summary="Test summary",
            source_url="https://example.com/test",
            source_platform="blog",
        )
        assert brief.content_hash
        assert len(brief.content_hash) == 64
        assert all(c in "0123456789abcdef" for c in brief.content_hash)

    def test_create_deterministic_hash(self):
        brief1 = TrendBrief.create(
            title="Test",
            summary="Summary",
            source_url="https://example.com",
            source_platform="blog",
        )
        brief2 = TrendBrief.create(
            title="Test",
            summary="Summary",
            source_url="https://example.com",
            source_platform="blog",
        )
        assert brief1.content_hash == brief2.content_hash

    def test_different_content_different_hash(self):
        brief1 = TrendBrief.create(
            title="Test",
            summary="Summary",
            source_url="https://example.com",
            source_platform="blog",
        )
        brief2 = TrendBrief.create(
            title="Different",
            summary="Summary",
            source_url="https://example.com",
            source_platform="blog",
        )
        assert brief1.content_hash != brief2.content_hash

    def test_validation_fails_on_missing_fields(self):
        with pytest.raises(ValidationError):
            TrendBrief.create(
                title="",  # Empty title should fail
                summary="Summary",
                source_url="https://example.com",
                source_platform="blog",
            )

    def test_validation_fails_on_invalid_url(self):
        with pytest.raises(ValidationError):
            TrendBrief.create(
                title="Test",
                summary="Summary",
                source_url="not-a-url",
                source_platform="blog",
            )

    def test_extra_fields_forbidden(self):
        with pytest.raises(ValidationError):
            TrendBrief(
                title="Test",
                summary="Summary",
                source_url="https://example.com",
                source_platform="blog",
                content_hash="a" * 64,
                extra_field="not allowed",
            )


class TestContentPlan:
    def test_create_valid_plan(self):
        brief = TrendBrief.create(
            title="Test",
            summary="Summary",
            source_url="https://example.com",
            source_platform="blog",
        )
        plan = ContentPlan(
            trend_brief=brief,
            angle="Test angle",
            target_platforms=[Platform.LINKEDIN, Platform.X],
            key_points=["Point 1", "Point 2"],
            priority=5,
        )
        assert plan.trend_brief == brief
        assert len(plan.target_platforms) == 2

    def test_priority_bounds(self):
        brief = TrendBrief.create(
            title="Test",
            summary="Summary",
            source_url="https://example.com",
            source_platform="blog",
        )
        with pytest.raises(ValidationError):
            ContentPlan(
                trend_brief=brief,
                angle="Test",
                target_platforms=[Platform.LINKEDIN],
                key_points=["Point 1"],
                priority=0,  # Below minimum
            )
        with pytest.raises(ValidationError):
            ContentPlan(
                trend_brief=brief,
                angle="Test",
                target_platforms=[Platform.LINKEDIN],
                key_points=["Point 1"],
                priority=11,  # Above maximum
            )


class TestDraftAsset:
    def test_create_linkedin_draft(self):
        draft = DraftAsset(
            content_plan_id="plan123",
            platform=Platform.LINKEDIN,
            content_type=ContentType.LINKEDIN_POST,
            text="Test post content",
            character_count=18,
        )
        assert draft.platform == Platform.LINKEDIN
        assert draft.platform_limit_ok is True

    def test_create_x_draft(self):
        draft = DraftAsset(
            content_plan_id="plan123",
            platform=Platform.X,
            content_type=ContentType.X_THREAD,
            text="Short tweet",
            character_count=12,
        )
        assert draft.platform == Platform.X
        assert draft.platform_limit_ok is True

    def test_x_draft_exceeds_limit(self):
        long_text = "x" * 300
        draft = DraftAsset(
            content_plan_id="plan123",
            platform=Platform.X,
            content_type=ContentType.X_THREAD,
            text=long_text,
            character_count=300,
        )
        assert draft.platform_limit_ok is False


class TestCritiqueResult:
    def test_passed_result(self):
        result = CritiqueResult(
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
        assert result.should_retry is False

    def test_failed_result_with_retries(self):
        result = CritiqueResult(
            draft_id="draft123",
            passed=False,
            issues=["Fluff detected"],
            score_breakdown={
                "grounding": 0.8,
                "fluff": 0.5,
                "length": 1.0,
                "tone": 0.9,
            },
            retry_count=0,
            feedback_summary="Remove fluff",
        )
        assert result.should_retry is True

    def test_failed_result_no_retries_left(self):
        result = CritiqueResult(
            draft_id="draft123",
            passed=False,
            issues=["Fluff detected"],
            score_breakdown={
                "grounding": 0.8,
                "fluff": 0.5,
                "length": 1.0,
                "tone": 0.9,
            },
            retry_count=2,
            feedback_summary="Remove fluff",
        )
        assert result.should_retry is False


class TestPublishReceipt:
    def test_create_receipt(self):
        receipt = PublishReceipt(
            draft_id="draft123",
            platform=Platform.LINKEDIN,
            post_id="urn:li:share:abc123",
            post_url="https://linkedin.com/feed/update/urn:li:share:abc123",
        )
        assert receipt.post_id == "urn:li:share:abc123"
        assert receipt.platform == Platform.LINKEDIN


class TestVerificationReport:
    def test_create_report(self):
        report = VerificationReport(
            publish_receipt_id="receipt123",
            verified=True,
            http_status=200,
            content_match=True,
            latency_ms=1500,
        )
        assert report.verified is True
        assert report.http_status == 200


class TestEngineState:
    def test_default_state(self):
        state = EngineState()
        assert state.run_id
        assert state.started_at
        assert state.current_node == "researcher"
        assert state.retry_count == 0
        assert state.trend_briefs == []
        assert state.draft_assets == []

    def test_checkpoint_serialization(self):
        state = EngineState()
        checkpoint = state.to_checkpoint()
        assert "run_id" in checkpoint
        assert "started_at" in checkpoint

        restored = EngineState.from_checkpoint(checkpoint)
        assert restored.run_id == state.run_id
