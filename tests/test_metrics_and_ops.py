"""
Content Engine V1 — Metrics & Operations Tests

Covers:
- metrics.py aggregation functions
- CLI stats subcommand
- CLI purge-dry-runs subcommand
- 7-day topic deduplication in supervisor_node
"""

import json
import os
import tempfile
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

from src.cli import cmd_purge_dry_runs, cmd_stats
from src.nodes.supervisor import supervisor_node
from src.schemas.models import ContentPlan, EngineState, Platform, TrendBrief
from src.storage import db
from src.storage.db import (
    init_db,
    transaction,
    trend_brief_dedup_check,
    upsert_content_plan,
    upsert_trend_brief,
)
from src.utils.metrics import get_pipeline_summary, purge_dry_runs

# --- Test Fixtures ---


@pytest.fixture
def temp_db():
    """Create a temporary database for testing."""
    # Create a temp DB path that won't be locked by named temp file
    temp_path = Path(tempfile.mkstemp(suffix=".db")[1])

    original_db_path = db.DB_PATH
    db.DB_PATH = temp_path

    # Also update metrics module's reference (DB_PATH is now dynamically resolved)
    import src.utils.metrics as metrics_module

    metrics_module.DB_PATH = temp_path

    # Also update cli module's reference
    import src.cli

    src.cli.DB_PATH = temp_path

    init_db()

    yield temp_path

    # Clean up: close any pending operations, then remove
    db.DB_PATH = original_db_path
    try:
        os.unlink(temp_path)
    except PermissionError:
        # File may be locked; try again after a brief delay
        import time

        time.sleep(0.1)
        try:
            os.unlink(temp_path)
        except PermissionError:
            pass


@pytest.fixture
def sample_trend_brief():
    """Create a sample TrendBrief."""
    return TrendBrief.create(
        title="LangGraph v0.3: Conditional Edges & Human-in-the-Loop",
        summary="LangGraph 0.3 introduces conditional edges, retry policies, and human-in-the-loop checkpoints for deterministic agent orchestration.",
        source_url="https://langchain-ai.github.io/langgraph/concepts/v0.3/",
        source_platform="blog",
        author="LangChain Team",
    )


@pytest.fixture
def sample_content_plan(sample_trend_brief):
    """Create a sample ContentPlan."""
    return ContentPlan(
        trend_brief=sample_trend_brief,
        angle="Technical deep dive into LangGraph v0.3 conditional edges",
        target_platforms=[Platform.LINKEDIN, Platform.X],
        key_points=[
            "Conditional edges enable dynamic routing based on state",
            "Retry policies with exponential backoff built into StateGraph",
            "Human-in-the-loop checkpoints for approval workflows",
        ],
        visual_prompt="Architecture diagram of StateGraph with conditional edges",
        priority=8,
    )


def _insert_full_run(
    plan: ContentPlan, status: str = "COMPLETED", retry_count: int = 0
):
    """Helper to insert a complete run with drafts, critiques, receipts, verifications."""
    from uuid import uuid4

    from src.schemas.models import (
        ContentType,
        DraftAsset,
    )
    from src.storage.db import transaction

    plan_id = plan.trend_brief.content_hash

    # Insert drafts
    draft_ids = []
    for platform in plan.target_platforms:
        draft = DraftAsset(
            id=uuid4().hex[:12],
            content_plan_id=plan_id,
            platform=platform,
            content_type=ContentType.LINKEDIN_POST
            if platform == Platform.LINKEDIN
            else ContentType.X_THREAD,
            text=f"Sample {platform.value} post about {plan.trend_brief.title}",
            character_count=100,
            version=1,
            critique_feedback=None,
        )
        with transaction() as conn:
            conn.execute(
                """
                INSERT INTO draft_assets
                (id, content_plan_id, platform, content_type, text, media_paths, character_count, version, critique_feedback, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    draft.id,
                    draft.content_plan_id,
                    draft.platform.value,
                    draft.content_type.value,
                    draft.text,
                    json.dumps(draft.media_paths),
                    draft.character_count,
                    draft.version,
                    draft.critique_feedback,
                    draft.created_at.isoformat(),
                ),
            )
        draft_ids.append(draft.id)

    # Insert critique results
    for draft_id in draft_ids:
        passed = status != "FAILED_CRITIQUE"
        with transaction() as conn:
            conn.execute(
                """
                INSERT INTO critique_results
                (draft_id, passed, issues, score_breakdown, retry_count, feedback_summary, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    draft_id,
                    1 if passed else 0,
                    json.dumps([] if passed else ["Fluff detected"]),
                    json.dumps(
                        {
                            "grounding": 0.9,
                            "fluff": 0.95,
                            "length": 1.0,
                            "tone": 0.9,
                            "factuality": 0.95,
                        }
                    ),
                    retry_count,
                    "Looks good" if passed else "Needs work",
                    datetime.now(UTC).isoformat(),
                ),
            )

    # Insert publish receipts + verifications for COMPLETED
    if status == "COMPLETED":
        for draft_id in draft_ids:
            receipt_id = uuid4().hex[:12]
            with transaction() as conn:
                platform = conn.execute(
                    "SELECT platform FROM draft_assets WHERE id = ?", (draft_id,)
                ).fetchone()["platform"]
                conn.execute(
                    """
                    INSERT INTO publish_receipts
                    (id, draft_id, platform, post_id, post_url, published_at, raw_response)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        receipt_id,
                        draft_id,
                        platform,
                        f"urn:li:share:{receipt_id}"
                        if platform == "linkedin"
                        else f"tweet_{receipt_id}",
                        f"https://linkedin.com/feed/update/urn:li:share:{receipt_id}"
                        if platform == "linkedin"
                        else f"https://x.com/user/status/{receipt_id}",
                        datetime.now(UTC).isoformat(),
                        json.dumps({"status": "published", "publisher_mode": "live"}),
                    ),
                )
                conn.execute(
                    """
                    INSERT INTO verification_reports
                    (publish_receipt_id, verified, http_status, content_match, screenshot_path, error_message, verified_at, latency_ms)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        receipt_id,
                        1,
                        200,
                        1,
                        None,
                        None,
                        datetime.now(UTC).isoformat(),
                        1500,
                    ),
                )


# --- Tests for metrics.py ---


class TestMetricsAggregation:
    def test_get_pipeline_summary_empty_db(self, temp_db):
        """Empty database returns zeros."""
        summary = get_pipeline_summary()

        assert summary["total_runs"] == 0
        assert summary["completed_runs"] == 0
        assert summary["failed_critique_runs"] == 0
        assert summary["pass_rate_pct"] == 0.0
        assert summary["avg_retry_count"] == 0.0
        assert all(v == 0.0 for v in summary["avg_critique_scores"].values())
        assert summary["top_source_platforms"] == {}
        assert summary["outbox"] == {}
        assert summary["recent_runs"] == []

    def test_get_pipeline_summary_with_data(self, temp_db, sample_content_plan):
        """Database with runs returns correct aggregates."""
        upsert_trend_brief(sample_content_plan.trend_brief)
        upsert_content_plan(sample_content_plan)
        _insert_full_run(sample_content_plan, status="COMPLETED", retry_count=0)

        # Add a failed run
        failed_brief = TrendBrief.create(
            title="Failed Trend",
            summary="This will fail critique",
            source_url="https://example.com/failed",
            source_platform="blog",
        )
        failed_plan = ContentPlan(
            trend_brief=failed_brief,
            angle="Failed angle",
            target_platforms=[Platform.LINKEDIN],
            key_points=["Point 1"],
            priority=5,
        )
        upsert_trend_brief(failed_brief)
        upsert_content_plan(failed_plan)
        _insert_full_run(failed_plan, status="FAILED_CRITIQUE", retry_count=2)

        summary = get_pipeline_summary()

        assert summary["total_runs"] == 2
        assert summary["completed_runs"] == 1
        assert summary["failed_critique_runs"] == 1
        assert summary["pass_rate_pct"] == 50.0
        assert summary["avg_retry_count"] == 2.0  # Only failed run has retries > 0
        assert summary["avg_critique_scores"]["grounding"] > 0
        assert "blog" in summary["top_source_platforms"]
        assert summary["top_source_platforms"]["blog"] == 2
        assert summary["outbox"].get("published", 0) == 2  # 2 drafts published
        assert len(summary["recent_runs"]) == 2

    def test_purge_dry_runs_removes_mock_data(self, temp_db):
        """purge_dry_runs deletes records with DRY_RUN markers."""
        # Insert a dry-run trend brief (raw_json contains DRY_RUN)
        dry_brief = TrendBrief.create(
            title="Dry Run Trend",
            summary="Mock trend for dry-run",
            source_url="https://example.com/dry",
            source_platform="blog",
        )
        # Manually insert with DRY_RUN in raw_json
        with transaction() as conn:
            conn.execute(
                """
                INSERT INTO trend_briefs
                (content_hash, title, summary, source_url, source_platform, author, published_at, fetched_at,
                 novelty_score, audience_fit_score, engagement_signals, raw_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    dry_brief.content_hash,
                    dry_brief.title,
                    dry_brief.summary,
                    dry_brief.source_url,
                    dry_brief.source_platform,
                    dry_brief.author,
                    dry_brief.published_at.isoformat()
                    if dry_brief.published_at
                    else None,
                    dry_brief.fetched_at.isoformat(),
                    dry_brief.novelty_score,
                    dry_brief.audience_fit_score,
                    json.dumps(dry_brief.engagement_signals),
                    dry_brief.model_dump_json(),  # Use model_dump_json for proper serialization
                ),
            )

        dry_plan = ContentPlan(
            trend_brief=dry_brief,
            angle="DRY_RUN test angle",
            target_platforms=[Platform.LINKEDIN],
            key_points=["Point 1"],
            priority=5,
        )
        upsert_content_plan(dry_plan)

        # Insert draft + critique + receipt for the dry run
        from uuid import uuid4

        from src.schemas.models import ContentType, DraftAsset

        draft = DraftAsset(
            id=uuid4().hex[:12],
            content_plan_id=dry_brief.content_hash,
            platform=Platform.LINKEDIN,
            content_type=ContentType.LINKEDIN_POST,
            text="Dry run draft",
            character_count=20,
            version=1,
        )
        with transaction() as conn:
            conn.execute(
                """
                INSERT INTO draft_assets
                (id, content_plan_id, platform, content_type, text, media_paths, character_count, version, critique_feedback, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    draft.id,
                    draft.content_plan_id,
                    draft.platform.value,
                    draft.content_type.value,
                    draft.text,
                    json.dumps(draft.media_paths),
                    draft.character_count,
                    draft.version,
                    draft.critique_feedback,
                    draft.created_at.isoformat(),
                ),
            )

            conn.execute(
                """
                INSERT INTO critique_results
                (draft_id, passed, issues, score_breakdown, retry_count, feedback_summary, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    draft.id,
                    1,
                    json.dumps([]),
                    json.dumps(
                        {
                            "grounding": 1.0,
                            "fluff": 1.0,
                            "length": 1.0,
                            "tone": 1.0,
                            "factuality": 1.0,
                        }
                    ),
                    0,
                    "Mock passed",
                    datetime.now(UTC).isoformat(),
                ),
            )

            conn.execute(
                """
                INSERT INTO publish_receipts
                (id, draft_id, platform, post_id, post_url, published_at, raw_response)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    uuid4().hex[:12],
                    draft.id,
                    "linkedin",
                    "mock_post_id",
                    "file:///tmp/mock.json",
                    datetime.now(UTC).isoformat(),
                    json.dumps({"status": "queued", "mode": "local_queue"}),
                ),
            )

        # Verify data exists before purge
        summary_before = get_pipeline_summary()
        assert summary_before["total_runs"] >= 1

        # Purge
        deleted = purge_dry_runs()

        # Verify deletions
        assert deleted["content_plans"] >= 1
        assert deleted["trend_briefs"] >= 1
        assert deleted["draft_assets"] >= 1
        assert deleted["critique_results"] >= 1
        assert deleted["publish_receipts"] >= 1

        # Verify data is gone
        summary_after = get_pipeline_summary()
        assert (
            summary_after["total_runs"]
            == summary_before["total_runs"] - deleted["content_plans"]
        )

    def test_purge_dry_runs_noop_when_clean(self, temp_db, sample_content_plan):
        """purge_dry_runs returns zeros when no dry-run data exists."""
        upsert_trend_brief(sample_content_plan.trend_brief)
        upsert_content_plan(sample_content_plan)
        _insert_full_run(sample_content_plan, status="COMPLETED")

        deleted = purge_dry_runs()

        assert all(v == 0 for v in deleted.values())


# --- Tests for CLI stats ---


class TestCLIStats:
    def test_cmd_stats_empty_db(self, temp_db, capsys):
        """cmd_stats runs without error on empty DB."""

        # Create a mock args object
        class Args:
            pass

        args = Args()
        result = cmd_stats(args)

        assert result == 0
        captured = capsys.readouterr()
        assert "CONTENT ENGINE V1 — PIPELINE PERFORMANCE" in captured.out
        assert "Total Runs:          0" in captured.out

    def test_cmd_stats_with_data(self, temp_db, sample_content_plan, capsys):
        """cmd_stats displays formatted summary."""
        upsert_trend_brief(sample_content_plan.trend_brief)
        upsert_content_plan(sample_content_plan)
        _insert_full_run(sample_content_plan, status="COMPLETED")

        class Args:
            pass

        args = Args()
        result = cmd_stats(args)

        assert result == 0
        captured = capsys.readouterr()
        assert "Total Runs:          1" in captured.out
        assert "Completed:           1" in captured.out
        assert "Pass Rate:" in captured.out
        assert "AVG CRITIQUE SCORES:" in captured.out
        assert "TOP SOURCE PLATFORMS:" in captured.out
        assert "blog" in captured.out
        assert "OUTBOX STATUS:" in captured.out
        assert "RECENT RUNS" in captured.out


# --- Tests for CLI purge-dry-runs ---


class TestCLIPurgeDryRuns:
    def test_cmd_purge_dry_runs_noop(self, temp_db, capsys):
        """cmd_purge_dry_runs succeeds when nothing to purge."""

        class Args:
            pass

        args = Args()
        result = cmd_purge_dry_runs(args)

        assert result == 0
        captured = capsys.readouterr()
        assert "No dry-run records found" in captured.out

    def test_cmd_purge_dry_runs_with_data(self, temp_db, capsys):
        """cmd_purge_dry_runs deletes and reports counts."""
        # Insert dry-run data
        dry_brief = TrendBrief.create(
            title="Dry Run Trend",
            summary="Mock",
            source_url="https://example.com/dry",
            source_platform="blog",
        )
        with transaction() as conn:
            conn.execute(
                """
                INSERT INTO trend_briefs
                (content_hash, title, summary, source_url, source_platform, author, published_at, fetched_at,
                 novelty_score, audience_fit_score, engagement_signals, raw_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    dry_brief.content_hash,
                    dry_brief.title,
                    dry_brief.summary,
                    dry_brief.source_url,
                    dry_brief.source_platform,
                    dry_brief.author,
                    None,
                    dry_brief.fetched_at.isoformat(),
                    dry_brief.novelty_score,
                    dry_brief.audience_fit_score,
                    json.dumps(dry_brief.engagement_signals),
                    dry_brief.model_dump_json(),  # Use model_dump_json for proper serialization
                ),
            )

        dry_plan = ContentPlan(
            trend_brief=dry_brief,
            angle="DRY_RUN angle",
            target_platforms=[Platform.LINKEDIN],
            key_points=["Point 1"],
            priority=5,
        )
        upsert_content_plan(dry_plan)

        from uuid import uuid4

        from src.schemas.models import ContentType, DraftAsset

        draft = DraftAsset(
            id=uuid4().hex[:12],
            content_plan_id=dry_brief.content_hash,
            platform=Platform.LINKEDIN,
            content_type=ContentType.LINKEDIN_POST,
            text="Dry run draft",
            character_count=20,
            version=1,
        )
        with transaction() as conn:
            conn.execute(
                """
                INSERT INTO draft_assets
                (id, content_plan_id, platform, content_type, text, media_paths, character_count, version, critique_feedback, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    draft.id,
                    draft.content_plan_id,
                    draft.platform.value,
                    draft.content_type.value,
                    draft.text,
                    json.dumps(draft.media_paths),
                    draft.character_count,
                    draft.version,
                    draft.critique_feedback,
                    draft.created_at.isoformat(),
                ),
            )

        class Args:
            pass

        args = Args()
        result = cmd_purge_dry_runs(args)

        assert result == 0
        captured = capsys.readouterr()
        assert "Deleted" in captured.out
        assert "content_plans" in captured.out
        assert "trend_briefs" in captured.out
        assert "Outbox and stats are now clean" in captured.out


# --- Tests for 7-day Topic Deduplication ---


class TestTopicDeduplication:
    def test_trend_brief_dedup_check_no_duplicate(self, temp_db, sample_trend_brief):
        """New URL/title returns False (not duplicate)."""
        result = trend_brief_dedup_check(
            source_url="https://example.com/new-article",
            title="Completely New Title",
        )
        assert result is False

    def test_trend_brief_dedup_check_duplicate_url(self, temp_db, sample_trend_brief):
        """Same URL within window returns True (duplicate)."""
        upsert_trend_brief(sample_trend_brief)
        # Also insert a content plan so dedup check finds it
        sample_plan = ContentPlan(
            trend_brief=sample_trend_brief,
            angle="Test angle",
            target_platforms=[Platform.LINKEDIN],
            key_points=["Point 1"],
            priority=5,
        )
        upsert_content_plan(sample_plan)

        result = trend_brief_dedup_check(
            source_url=sample_trend_brief.source_url,
            title="Different Title",
        )
        assert result is True

    def test_trend_brief_dedup_check_duplicate_title(self, temp_db, sample_trend_brief):
        """Same title within window returns True (duplicate)."""
        upsert_trend_brief(sample_trend_brief)
        # Also insert a content plan so dedup check finds it
        sample_plan = ContentPlan(
            trend_brief=sample_trend_brief,
            angle="Test angle",
            target_platforms=[Platform.LINKEDIN],
            key_points=["Point 1"],
            priority=5,
        )
        upsert_content_plan(sample_plan)

        result = trend_brief_dedup_check(
            source_url="https://example.com/different-url",
            title=sample_trend_brief.title,
        )
        assert result is True

    def test_trend_brief_dedup_check_outside_window(self, temp_db, sample_trend_brief):
        """Same URL/title outside window returns False (not duplicate)."""
        # Insert with old fetched_at (8 days ago) AND a content plan
        with transaction() as conn:
            old_date = (datetime.now(UTC) - timedelta(days=8)).isoformat()
            conn.execute(
                """
                INSERT INTO trend_briefs
                (content_hash, title, summary, source_url, source_platform, author, published_at, fetched_at,
                 novelty_score, audience_fit_score, engagement_signals, raw_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    sample_trend_brief.content_hash,
                    sample_trend_brief.title,
                    sample_trend_brief.summary,
                    sample_trend_brief.source_url,
                    sample_trend_brief.source_platform,
                    sample_trend_brief.author,
                    sample_trend_brief.published_at.isoformat()
                    if sample_trend_brief.published_at
                    else None,
                    old_date,
                    sample_trend_brief.novelty_score,
                    sample_trend_brief.audience_fit_score,
                    json.dumps(sample_trend_brief.engagement_signals),
                    sample_trend_brief.model_dump_json(),
                ),
            )

        # Insert content plan for the old trend brief
        old_plan = ContentPlan(
            trend_brief=sample_trend_brief,
            angle="Old angle for testing",
            target_platforms=[Platform.LINKEDIN],
            key_points=["Point 1"],
            priority=5,
        )
        upsert_content_plan(old_plan)

        result = trend_brief_dedup_check(
            source_url=sample_trend_brief.source_url,
            title=sample_trend_brief.title,
        )
        assert result is False

    def test_trend_brief_dedup_check_respects_env_var(
        self, temp_db, sample_trend_brief, monkeypatch
    ):
        """DEDUP_WINDOW_DAYS environment variable changes the window."""
        # Insert at 3 days ago with a content plan
        with transaction() as conn:
            three_days_ago = (datetime.now(UTC) - timedelta(days=3)).isoformat()
            conn.execute(
                """
                INSERT INTO trend_briefs
                (content_hash, title, summary, source_url, source_platform, author, published_at, fetched_at,
                 novelty_score, audience_fit_score, engagement_signals, raw_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    sample_trend_brief.content_hash,
                    sample_trend_brief.title,
                    sample_trend_brief.summary,
                    sample_trend_brief.source_url,
                    sample_trend_brief.source_platform,
                    sample_trend_brief.author,
                    sample_trend_brief.published_at.isoformat()
                    if sample_trend_brief.published_at
                    else None,
                    three_days_ago,
                    sample_trend_brief.novelty_score,
                    sample_trend_brief.audience_fit_score,
                    json.dumps(sample_trend_brief.engagement_signals),
                    sample_trend_brief.model_dump_json(),
                ),
            )

        # Insert content plan for the trend brief
        plan = ContentPlan(
            trend_brief=sample_trend_brief,
            angle="Test angle",
            target_platforms=[Platform.LINKEDIN],
            key_points=["Point 1"],
            priority=5,
        )
        upsert_content_plan(plan)

        # Default window (7 days) - should be duplicate
        result_default = trend_brief_dedup_check(
            source_url=sample_trend_brief.source_url,
            title=sample_trend_brief.title,
        )
        assert result_default is True

        # Change window to 2 days via env var
        monkeypatch.setenv("DEDUP_WINDOW_DAYS", "2")
        # Need to reimport to pick up new env var
        import importlib

        import src.storage.db as db_module

        importlib.reload(db_module)

        result_short = db_module.trend_brief_dedup_check(
            source_url=sample_trend_brief.source_url,
            title=sample_trend_brief.title,
        )
        assert result_short is False


class TestSupervisorDeduplication:
    @pytest.mark.asyncio
    async def test_supervisor_filters_duplicate_url(self, temp_db, sample_trend_brief):
        """supervisor_node skips trends with URL already in DB within window."""
        # Pre-insert a trend brief AND a content plan (required for dedup check)
        upsert_trend_brief(sample_trend_brief)
        sample_plan = ContentPlan(
            trend_brief=sample_trend_brief,
            angle="Test angle",
            target_platforms=[Platform.LINKEDIN],
            key_points=["Point 1"],
            priority=5,
        )
        upsert_content_plan(sample_plan)

        # Create state with the SAME trend brief (duplicate URL)
        # NO DRY_RUN error - we want to test deduplication
        state = EngineState(
            trend_briefs=[sample_trend_brief],
            errors=[],
        )

        # Mock LLM to return a valid plan
        mock_response = json.dumps(
            {
                "angle": "Test angle",
                "target_platforms": ["linkedin", "x"],
                "key_points": ["Point 1", "Point 2", "Point 3"],
                "visual_prompt": None,
                "priority": 5,
            }
        )

        with patch("src.nodes.supervisor.get_llm_client") as mock_get_client:
            mock_client = AsyncMock()
            mock_client.acall_reason.return_value = mock_response
            mock_get_client.return_value = mock_client

            result_state = await supervisor_node(state)

        # Should error because all trends filtered out
        assert result_state.current_node == "ERROR"
        assert any("deduplication" in e.lower() for e in result_state.errors)

    @pytest.mark.asyncio
    async def test_supervisor_filters_duplicate_title(
        self, temp_db, sample_trend_brief
    ):
        """supervisor_node skips trends with title already in DB within window."""
        upsert_trend_brief(sample_trend_brief)
        # Also insert a content plan so dedup check finds it
        sample_plan = ContentPlan(
            trend_brief=sample_trend_brief,
            angle="Test angle",
            target_platforms=[Platform.LINKEDIN],
            key_points=["Point 1"],
            priority=5,
        )
        upsert_content_plan(sample_plan)

        # Create a NEW brief with same title but different URL
        duplicate_brief = TrendBrief.create(
            title=sample_trend_brief.title,  # Same title
            summary="Different summary",
            source_url="https://example.com/different-url",  # Different URL
            source_platform="blog",
        )

        state = EngineState(
            trend_briefs=[duplicate_brief],
            errors=[],  # No DRY_RUN - test deduplication
        )

        mock_response = json.dumps(
            {
                "angle": "Test angle",
                "target_platforms": ["linkedin"],
                "key_points": ["Point 1", "Point 2", "Point 3"],
                "visual_prompt": None,
                "priority": 5,
            }
        )

        with patch("src.nodes.supervisor.get_llm_client") as mock_get_client:
            mock_client = AsyncMock()
            mock_client.acall_reason.return_value = mock_response
            mock_get_client.return_value = mock_client

            result_state = await supervisor_node(state)

        assert result_state.current_node == "ERROR"
        assert any("deduplication" in e.lower() for e in result_state.errors)

    @pytest.mark.asyncio
    async def test_supervisor_allows_non_duplicate(self, temp_db, sample_trend_brief):
        """supervisor_node processes trends not in DB."""
        # Create a completely new trend brief
        new_brief = TrendBrief.create(
            title="Brand New Trend: AutoGen 0.5 Released",
            summary="Microsoft releases AutoGen 0.5 with nested chat support.",
            source_url="https://microsoft.github.io/autogen/0.5/",
            source_platform="blog",
        )

        state = EngineState(
            trend_briefs=[new_brief],
            errors=["DRY_RUN"],  # Dry-run mode - no deduplication
        )

        mock_response = json.dumps(
            {
                "angle": "AutoGen 0.5 nested chats deep dive",
                "target_platforms": ["linkedin", "x"],
                "key_points": [
                    "Nested chat architecture enables hierarchical agents",
                    "Improved GroupChat manager with dynamic speaker selection",
                    "Better tool integration with function calling",
                ],
                "visual_prompt": None,
                "priority": 8,
            }
        )

        with patch("src.nodes.supervisor.get_llm_client") as mock_get_client:
            mock_client = AsyncMock()
            mock_client.acall_reason.return_value = mock_response
            mock_get_client.return_value = mock_client

            result_state = await supervisor_node(state)

        assert result_state.current_node == "creator"
        assert result_state.content_plan is not None
        assert result_state.content_plan.trend_brief.title == new_brief.title

    @pytest.mark.asyncio
    async def test_supervisor_mixed_duplicate_and_new(
        self, temp_db, sample_trend_brief
    ):
        """supervisor_node filters duplicates but processes new trends."""
        upsert_trend_brief(sample_trend_brief)
        # Insert content plan so the first trend is detected as duplicate
        sample_plan = ContentPlan(
            trend_brief=sample_trend_brief,
            angle="Technical deep dive into LangGraph v0.3",
            target_platforms=[Platform.LINKEDIN],
            key_points=["Point 1"],
            priority=5,
        )
        upsert_content_plan(sample_plan)

        new_brief = TrendBrief.create(
            title="New Trend: Nemotron 4 Released",
            summary="NVIDIA announces Nemotron 4 with 1T params.",
            source_url="https://nvidia.com/nemotron4",
            source_platform="blog",
        )

        # Mix: duplicate first, new second
        # NO DRY_RUN - test that deduplication works and new trend is processed
        state = EngineState(
            trend_briefs=[sample_trend_brief, new_brief],
            errors=[],
        )

        mock_response = json.dumps(
            {
                "angle": "Nemotron 4 architecture analysis",
                "target_platforms": ["linkedin"],
                "key_points": [
                    "1T parameter scaling laws",
                    "Training infrastructure innovations",
                    "Inference optimization with tensor parallelism",
                ],
                "visual_prompt": None,
                "priority": 9,
            }
        )

        with patch("src.nodes.supervisor.get_llm_client") as mock_get_client:
            mock_client = AsyncMock()
            mock_client.acall_reason.return_value = mock_response
            mock_get_client.return_value = mock_client

            result_state = await supervisor_node(state)

        # Should process the new trend (second one after filtering)
        assert result_state.current_node == "creator"
        assert result_state.content_plan is not None
        assert result_state.content_plan.trend_brief.title == new_brief.title


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
