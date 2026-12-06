"""
Content Engine V1 — SQLite Storage Tests
"""

import os
import tempfile
from pathlib import Path

import pytest

from src.schemas.models import (
    ContentPlan,
    CritiqueResult,
    DraftAsset,
    Platform,
    PublishReceipt,
    TrendBrief,
    VerificationReport,
)
from src.storage import db
from src.storage.db import (
    get_all_trend_briefs,
    get_content_plan,
    get_db_stats,
    get_draft_asset,
    get_latest_critique,
    get_publish_receipt,
    get_trend_brief,
    get_verification_report,
    insert_critique_result,
    insert_draft_asset,
    insert_publish_receipt,
    insert_verification_report,
    trend_brief_exists,
    upsert_content_plan,
    upsert_trend_brief,
)


@pytest.fixture
def temp_db():
    """Create a temporary database for testing."""
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
        temp_path = Path(f.name)

    # Override DB_PATH for testing
    original_path = db.DB_PATH
    db.DB_PATH = temp_path
    db.init_db()

    yield

    # Cleanup
    db.DB_PATH = original_path
    if os.path.exists(temp_path):
        os.unlink(temp_path)


class TestTrendBriefStorage:
    def test_upsert_and_get(self, temp_db):
        brief = TrendBrief.create(
            title="Test Trend",
            summary="Test summary",
            source_url="https://example.com/test",
            source_platform="blog",
            author="Test Author",
        )

        # First insert
        is_new = upsert_trend_brief(brief)
        assert is_new is True

        # Retrieve
        retrieved = get_trend_brief(brief.content_hash)
        assert retrieved is not None
        assert retrieved.title == "Test Trend"
        assert retrieved.content_hash == brief.content_hash

        # Second insert (update)
        is_new = upsert_trend_brief(brief)
        assert is_new is False

    def test_deduplication(self, temp_db):
        brief1 = TrendBrief.create(
            title="Test",
            summary="Summary",
            source_url="https://example.com/1",
            source_platform="blog",
        )
        brief2 = TrendBrief.create(
            title="Test",
            summary="Summary",
            source_url="https://example.com/1",
            source_platform="blog",
        )

        # Same content_hash
        assert brief1.content_hash == brief2.content_hash

        upsert_trend_brief(brief1)
        upsert_trend_brief(brief2)

        # Should only have one record
        briefs = get_all_trend_briefs()
        assert len(briefs) == 1

    def test_trend_brief_exists(self, temp_db):
        brief = TrendBrief.create(
            title="Test",
            summary="Summary",
            source_url="https://example.com/test",
            source_platform="blog",
        )
        assert trend_brief_exists(brief.content_hash) is False

        upsert_trend_brief(brief)
        assert trend_brief_exists(brief.content_hash) is True

    def test_get_all_briefs(self, temp_db):
        for i in range(5):
            brief = TrendBrief.create(
                title=f"Trend {i}",
                summary=f"Summary {i}",
                source_url=f"https://example.com/{i}",
                source_platform="blog",
            )
            upsert_trend_brief(brief)

        briefs = get_all_trend_briefs(limit=3)
        assert len(briefs) == 3

        briefs_all = get_all_trend_briefs(limit=100)
        assert len(briefs_all) == 5


class TestContentPlanStorage:
    def test_upsert_and_get(self, temp_db):
        brief = TrendBrief.create(
            title="Test",
            summary="Summary",
            source_url="https://example.com/test",
            source_platform="blog",
        )
        upsert_trend_brief(brief)  # Must insert trend_brief first for FK
        plan = ContentPlan(
            trend_brief=brief,
            angle="Test angle",
            target_platforms=[Platform.LINKEDIN, Platform.X],
            key_points=["Point 1", "Point 2"],
            priority=8,
        )

        upsert_content_plan(plan)
        retrieved = get_content_plan(brief.content_hash)

        assert retrieved is not None
        assert retrieved.angle == "Test angle"
        assert len(retrieved.target_platforms) == 2
        assert retrieved.key_points == ["Point 1", "Point 2"]
        assert retrieved.priority == 8


class TestDraftAssetStorage:
    def test_insert_and_get(self, temp_db):
        brief = TrendBrief.create(
            title="Test",
            summary="Summary",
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
        upsert_content_plan(plan)

        draft = DraftAsset(
            content_plan_id=brief.content_hash,
            platform=Platform.LINKEDIN,
            content_type="linkedin_post",
            text="Test post content",
            character_count=18,
            version=1,
        )

        insert_draft_asset(draft)
        retrieved = get_draft_asset(draft.id)

        assert retrieved is not None
        assert retrieved.id == draft.id
        assert retrieved.text == "Test post content"
        assert retrieved.version == 1

    def test_get_drafts_for_plan(self, temp_db):
        brief = TrendBrief.create(
            title="Test",
            summary="Summary",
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
        upsert_content_plan(plan)

        draft1 = DraftAsset(
            content_plan_id=brief.content_hash,
            platform=Platform.LINKEDIN,
            content_type="linkedin_post",
            text="Version 1",
            character_count=9,
            version=1,
        )
        draft2 = DraftAsset(
            content_plan_id=brief.content_hash,
            platform=Platform.LINKEDIN,
            content_type="linkedin_post",
            text="Version 2",
            character_count=9,
            version=2,
        )

        insert_draft_asset(draft1)
        insert_draft_asset(draft2)

        drafts = db.get_drafts_for_plan(brief.content_hash)
        assert len(drafts) == 2
        # Should be ordered by version DESC
        assert drafts[0].version == 2
        assert drafts[1].version == 1


class TestCritiqueResultStorage:
    def test_insert_and_get_latest(self, temp_db):
        brief = TrendBrief.create(
            title="Test",
            summary="Summary",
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
        upsert_content_plan(plan)

        draft = DraftAsset(
            content_plan_id=brief.content_hash,
            platform=Platform.LINKEDIN,
            content_type="linkedin_post",
            text="Test post",
            character_count=9,
            version=1,
        )
        insert_draft_asset(draft)

        result = CritiqueResult(
            draft_id=draft.id,
            passed=False,
            issues=["Fluff detected"],
            score_breakdown={"fluff": 0.5},
            retry_count=0,
            feedback_summary="Remove fluff",
        )

        insert_critique_result(result)
        latest = get_latest_critique(draft.id)

        assert latest is not None
        assert latest.passed is False
        assert "Fluff detected" in latest.issues
        assert latest.retry_count == 0


class TestPublishReceiptStorage:
    def test_insert_and_get(self, temp_db):
        brief = TrendBrief.create(
            title="Test",
            summary="Summary",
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
        upsert_content_plan(plan)

        draft = DraftAsset(
            content_plan_id=brief.content_hash,
            platform=Platform.LINKEDIN,
            content_type="linkedin_post",
            text="Test post",
            character_count=9,
            version=1,
        )
        insert_draft_asset(draft)

        receipt = PublishReceipt(
            draft_id=draft.id,
            platform=Platform.LINKEDIN,
            post_id="urn:li:share:abc123",
            post_url="https://linkedin.com/feed/update/urn:li:share:abc123",
            raw_response={"mock": True},
        )

        insert_publish_receipt(receipt)
        retrieved = get_publish_receipt(receipt.id)

        assert retrieved is not None
        assert retrieved.post_id == "urn:li:share:abc123"
        assert retrieved.draft_id == draft.id


class TestVerificationReportStorage:
    def test_insert_and_get(self, temp_db):
        brief = TrendBrief.create(
            title="Test",
            summary="Summary",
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
        upsert_content_plan(plan)

        draft = DraftAsset(
            content_plan_id=brief.content_hash,
            platform=Platform.LINKEDIN,
            content_type="linkedin_post",
            text="Test post",
            character_count=9,
            version=1,
        )
        insert_draft_asset(draft)

        receipt = PublishReceipt(
            draft_id=draft.id,
            platform=Platform.LINKEDIN,
            post_id="urn:li:share:abc123",
            post_url="https://linkedin.com/feed/update/urn:li:share:abc123",
        )
        insert_publish_receipt(receipt)

        report = VerificationReport(
            publish_receipt_id=receipt.id,
            verified=True,
            http_status=200,
            content_match=True,
            latency_ms=1500,
        )

        insert_verification_report(report)
        retrieved = get_verification_report(receipt.id)

        assert retrieved is not None
        assert retrieved.verified is True
        assert retrieved.http_status == 200


class TestDBStats:
    def test_get_stats(self, temp_db):
        stats = get_db_stats()
        assert all(count == 0 for count in stats.values())

        brief = TrendBrief.create(
            title="Test",
            summary="Summary",
            source_url="https://example.com/test",
            source_platform="blog",
        )
        upsert_trend_brief(brief)

        stats = get_db_stats()
        assert stats["trend_briefs"] == 1
