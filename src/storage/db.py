"""
Content Engine V1 — SQLite Persistence Layer

Provides deduplication via content_hash, and stores drafts, publish receipts,
and verification reports. All operations are synchronous for simplicity.
"""

from __future__ import annotations

import json
import os
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

from src.schemas.models import (
    ContentPlan,
    CritiqueResult,
    DraftAsset,
    PublishReceipt,
    TrendBrief,
    VerificationReport,
)

DB_PATH = Path(os.environ.get("DATABASE_PATH", "data/content_engine.db")).resolve()
DEDUP_WINDOW_DAYS = int(os.environ.get("DEDUP_WINDOW_DAYS", "7"))

SCHEMA_SQL = """
-- Trend briefs (research output, deduplicated by content_hash)
CREATE TABLE IF NOT EXISTS trend_briefs (
    content_hash TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    summary TEXT NOT NULL,
    source_url TEXT NOT NULL,
    source_platform TEXT NOT NULL,
    author TEXT,
    published_at TEXT,
    fetched_at TEXT NOT NULL,
    novelty_score REAL NOT NULL,
    audience_fit_score REAL NOT NULL,
    engagement_signals TEXT NOT NULL,  -- JSON
    raw_json TEXT NOT NULL  -- Full model dump for audit
);

-- Content plans (supervisor decisions)
CREATE TABLE IF NOT EXISTS content_plans (
    id TEXT PRIMARY KEY,  -- trend_brief.content_hash
    trend_brief_hash TEXT NOT NULL REFERENCES trend_briefs(content_hash),
    angle TEXT NOT NULL,
    target_platforms TEXT NOT NULL,  -- JSON array
    key_points TEXT NOT NULL,  -- JSON array
    visual_prompt TEXT,
    priority INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    FOREIGN KEY (trend_brief_hash) REFERENCES trend_briefs(content_hash)
);

-- Draft assets (creator output)
CREATE TABLE IF NOT EXISTS draft_assets (
    id TEXT PRIMARY KEY,
    content_plan_id TEXT NOT NULL REFERENCES content_plans(id),
    platform TEXT NOT NULL,
    content_type TEXT NOT NULL,
    text TEXT NOT NULL,
    media_paths TEXT NOT NULL,  -- JSON array
    character_count INTEGER NOT NULL,
    version INTEGER NOT NULL,
    critique_feedback TEXT,
    created_at TEXT NOT NULL
);

-- Critique results (critic output)
CREATE TABLE IF NOT EXISTS critique_results (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    draft_id TEXT NOT NULL REFERENCES draft_assets(id),
    passed INTEGER NOT NULL,  -- 0 or 1
    issues TEXT NOT NULL,  -- JSON array
    score_breakdown TEXT NOT NULL,  -- JSON object
    retry_count INTEGER NOT NULL,
    feedback_summary TEXT NOT NULL,
    created_at TEXT NOT NULL
);

-- Publish receipts (publisher output)
CREATE TABLE IF NOT EXISTS publish_receipts (
    id TEXT PRIMARY KEY,  -- UUID
    draft_id TEXT NOT NULL REFERENCES draft_assets(id),
    platform TEXT NOT NULL,
    post_id TEXT NOT NULL,
    post_url TEXT NOT NULL,
    published_at TEXT NOT NULL,
    raw_response TEXT NOT NULL  -- JSON
);

-- Verification reports (verifier output)
CREATE TABLE IF NOT EXISTS verification_reports (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    publish_receipt_id TEXT NOT NULL REFERENCES publish_receipts(id),
    verified INTEGER NOT NULL,  -- 0 or 1
    http_status INTEGER NOT NULL,
    content_match INTEGER NOT NULL,  -- 0 or 1
    screenshot_path TEXT,
    error_message TEXT,
    verified_at TEXT NOT NULL,
    latency_ms INTEGER NOT NULL
);

-- Indexes for common queries
CREATE INDEX IF NOT EXISTS idx_trend_briefs_fetched_at ON trend_briefs(fetched_at);
CREATE INDEX IF NOT EXISTS idx_draft_assets_plan_id ON draft_assets(content_plan_id);
CREATE INDEX IF NOT EXISTS idx_critique_draft_id ON critique_results(draft_id);
CREATE INDEX IF NOT EXISTS idx_publish_draft_id ON publish_receipts(draft_id);
CREATE INDEX IF NOT EXISTS idx_verification_receipt_id ON verification_reports(publish_receipt_id);
"""


def get_connection() -> sqlite3.Connection:
    """Get a SQLite connection with row factory."""
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=30.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout = 30000")
    return conn


@contextmanager
def transaction() -> Iterator[sqlite3.Connection]:
    """Context manager for database transactions."""
    conn = get_connection()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db() -> None:
    """Initialize database schema."""
    with transaction() as conn:
        conn.executescript(SCHEMA_SQL)


# --- TrendBrief Operations ---


def upsert_trend_brief(brief: TrendBrief) -> bool:
    """
    Insert or update a TrendBrief. Returns True if newly inserted, False if updated.
    """
    with transaction() as conn:
        cursor = conn.execute(
            "SELECT content_hash FROM trend_briefs WHERE content_hash = ?",
            (brief.content_hash,),
        )
        exists = cursor.fetchone() is not None

        conn.execute(
            """
            INSERT OR REPLACE INTO trend_briefs
            (content_hash, title, summary, source_url, source_platform, author,
             published_at, fetched_at, novelty_score, audience_fit_score,
             engagement_signals, raw_json)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                brief.content_hash,
                brief.title,
                brief.summary,
                brief.source_url,
                brief.source_platform,
                brief.author,
                brief.published_at.isoformat() if brief.published_at else None,
                brief.fetched_at.isoformat(),
                brief.novelty_score,
                brief.audience_fit_score,
                json.dumps(brief.engagement_signals),
                brief.model_dump_json(),
            ),
        )
        return not exists


def get_trend_brief(content_hash: str) -> TrendBrief | None:
    """Retrieve a TrendBrief by content_hash."""
    with transaction() as conn:
        cursor = conn.execute(
            "SELECT raw_json FROM trend_briefs WHERE content_hash = ?",
            (content_hash,),
        )
        row = cursor.fetchone()
        if row:
            return TrendBrief.model_validate_json(row["raw_json"])
        return None


def get_all_trend_briefs(limit: int = 100, offset: int = 0) -> list[TrendBrief]:
    """Get recent trend briefs, newest first."""
    with transaction() as conn:
        cursor = conn.execute(
            "SELECT raw_json FROM trend_briefs ORDER BY fetched_at DESC LIMIT ? OFFSET ?",
            (limit, offset),
        )
        return [
            TrendBrief.model_validate_json(row["raw_json"]) for row in cursor.fetchall()
        ]


def trend_brief_exists(content_hash: str) -> bool:
    """Check if a trend brief with this hash already exists (deduplication)."""
    with transaction() as conn:
        cursor = conn.execute(
            "SELECT 1 FROM trend_briefs WHERE content_hash = ?",
            (content_hash,),
        )
        return cursor.fetchone() is not None


def trend_brief_dedup_check(source_url: str, title: str) -> bool:
    """
    Check if a TrendBrief with the same source_url or title exists within the deduplication window
    AND has already been processed into a ContentPlan.
    Returns True if duplicate found (should skip), False if unique.
    Uses DEDUP_WINDOW_DAYS (default 7) from environment.
    """
    from datetime import UTC, datetime, timedelta

    window_start = (datetime.now(UTC) - timedelta(days=DEDUP_WINDOW_DAYS)).isoformat()
    with transaction() as conn:
        cursor = conn.execute(
            """
            SELECT 1 FROM trend_briefs tb
            JOIN content_plans cp ON cp.trend_brief_hash = tb.content_hash
            WHERE (tb.source_url = ? OR tb.title = ?)
            AND tb.fetched_at >= ?
            LIMIT 1
            """,
            (source_url, title, window_start),
        )
        return cursor.fetchone() is not None


# --- ContentPlan Operations ---


def upsert_content_plan(plan: ContentPlan) -> None:
    """Insert or update a ContentPlan."""
    plan_id = plan.trend_brief.content_hash
    with transaction() as conn:
        conn.execute(
            """
            INSERT OR REPLACE INTO content_plans
            (id, trend_brief_hash, angle, target_platforms, key_points,
             visual_prompt, priority, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                plan_id,
                plan.trend_brief.content_hash,
                plan.angle,
                json.dumps([p.value for p in plan.target_platforms]),
                json.dumps(plan.key_points),
                plan.visual_prompt,
                plan.priority,
                datetime.now(UTC).isoformat(),
            ),
        )


def get_content_plan(plan_id: str) -> ContentPlan | None:
    """Retrieve a ContentPlan by ID (trend_brief.content_hash)."""
    with transaction() as conn:
        cursor = conn.execute(
            "SELECT * FROM content_plans WHERE id = ?",
            (plan_id,),
        )
        row = cursor.fetchone()
        if not row:
            return None

        # Need to fetch the trend_brief
        trend_brief = get_trend_brief(row["trend_brief_hash"])
        if not trend_brief:
            return None

        return ContentPlan(
            trend_brief=trend_brief,
            angle=row["angle"],
            target_platforms=[p for p in json.loads(row["target_platforms"])],
            key_points=json.loads(row["key_points"]),
            visual_prompt=row["visual_prompt"],
            priority=row["priority"],
        )


# --- DraftAsset Operations ---


def insert_draft_asset(draft: DraftAsset) -> None:
    """Insert a new DraftAsset."""
    with transaction() as conn:
        conn.execute(
            """
            INSERT INTO draft_assets
            (id, content_plan_id, platform, content_type, text, media_paths,
             character_count, version, critique_feedback, created_at)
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


def get_draft_asset(draft_id: str) -> DraftAsset | None:
    """Retrieve a DraftAsset by ID."""
    with transaction() as conn:
        cursor = conn.execute(
            "SELECT * FROM draft_assets WHERE id = ?",
            (draft_id,),
        )
        row = cursor.fetchone()
        if not row:
            return None
        return DraftAsset(
            id=row["id"],
            content_plan_id=row["content_plan_id"],
            platform=row["platform"],
            content_type=row["content_type"],
            text=row["text"],
            media_paths=json.loads(row["media_paths"]),
            character_count=row["character_count"],
            version=row["version"],
            critique_feedback=row["critique_feedback"],
            created_at=datetime.fromisoformat(row["created_at"]),
        )


def get_drafts_for_plan(plan_id: str) -> list[DraftAsset]:
    """Get all drafts for a content plan."""
    with transaction() as conn:
        cursor = conn.execute(
            "SELECT * FROM draft_assets WHERE content_plan_id = ? ORDER BY version DESC",
            (plan_id,),
        )
        return [
            DraftAsset(
                id=row["id"],
                content_plan_id=row["content_plan_id"],
                platform=row["platform"],
                content_type=row["content_type"],
                text=row["text"],
                media_paths=json.loads(row["media_paths"]),
                character_count=row["character_count"],
                version=row["version"],
                critique_feedback=row["critique_feedback"],
                created_at=datetime.fromisoformat(row["created_at"]),
            )
            for row in cursor.fetchall()
        ]


# --- CritiqueResult Operations ---


def insert_critique_result(result: CritiqueResult) -> int:
    """Insert a CritiqueResult, return the auto-increment ID."""
    with transaction() as conn:
        cursor = conn.execute(
            """
            INSERT INTO critique_results
            (draft_id, passed, issues, score_breakdown, retry_count, feedback_summary, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                result.draft_id,
                1 if result.passed else 0,
                json.dumps(result.issues),
                json.dumps(result.score_breakdown),
                result.retry_count,
                result.feedback_summary,
                datetime.now(UTC).isoformat(),
            ),
        )
        return cursor.lastrowid


def get_latest_critique(draft_id: str) -> CritiqueResult | None:
    """Get the most recent CritiqueResult for a draft."""
    with transaction() as conn:
        cursor = conn.execute(
            "SELECT * FROM critique_results WHERE draft_id = ? ORDER BY id DESC LIMIT 1",
            (draft_id,),
        )
        row = cursor.fetchone()
        if not row:
            return None
        return CritiqueResult(
            draft_id=row["draft_id"],
            passed=bool(row["passed"]),
            issues=json.loads(row["issues"]),
            score_breakdown=json.loads(row["score_breakdown"]),
            retry_count=row["retry_count"],
            feedback_summary=row["feedback_summary"],
        )


# --- PublishReceipt Operations ---


def insert_publish_receipt(receipt: PublishReceipt) -> None:
    """Insert a PublishReceipt."""
    with transaction() as conn:
        conn.execute(
            """
            INSERT INTO publish_receipts
            (id, draft_id, platform, post_id, post_url, published_at, raw_response)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                receipt.id,
                receipt.draft_id,
                receipt.platform.value,
                receipt.post_id,
                receipt.post_url,
                receipt.published_at.isoformat(),
                json.dumps(receipt.raw_response),
            ),
        )


def get_publish_receipt(receipt_id: str) -> PublishReceipt | None:
    """Retrieve a PublishReceipt by ID."""
    with transaction() as conn:
        cursor = conn.execute(
            "SELECT * FROM publish_receipts WHERE id = ?",
            (receipt_id,),
        )
        row = cursor.fetchone()
        if not row:
            return None
        return PublishReceipt(
            id=row["id"],
            draft_id=row["draft_id"],
            platform=row["platform"],
            post_id=row["post_id"],
            post_url=row["post_url"],
            published_at=datetime.fromisoformat(row["published_at"]),
            raw_response=json.loads(row["raw_response"]),
        )


# --- VerificationReport Operations ---


def insert_verification_report(report: VerificationReport) -> int:
    """Insert a VerificationReport, return the auto-increment ID."""
    with transaction() as conn:
        cursor = conn.execute(
            """
            INSERT INTO verification_reports
            (publish_receipt_id, verified, http_status, content_match,
             screenshot_path, error_message, verified_at, latency_ms)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                report.publish_receipt_id,
                1 if report.verified else 0,
                report.http_status,
                1 if report.content_match else 0,
                report.screenshot_path,
                report.error_message,
                report.verified_at.isoformat(),
                report.latency_ms,
            ),
        )
        return cursor.lastrowid


def get_verification_report(receipt_id: str) -> VerificationReport | None:
    """Get the verification report for a publish receipt."""
    with transaction() as conn:
        cursor = conn.execute(
            "SELECT * FROM verification_reports WHERE publish_receipt_id = ? ORDER BY id DESC LIMIT 1",
            (receipt_id,),
        )
        row = cursor.fetchone()
        if not row:
            return None
        return VerificationReport(
            publish_receipt_id=row["publish_receipt_id"],
            verified=bool(row["verified"]),
            http_status=row["http_status"],
            content_match=bool(row["content_match"]),
            screenshot_path=row["screenshot_path"],
            error_message=row["error_message"],
            verified_at=datetime.fromisoformat(row["verified_at"]),
            latency_ms=row["latency_ms"],
        )


# --- Utility ---


def get_db_stats() -> dict[str, int]:
    """Get table row counts for monitoring."""
    with transaction() as conn:
        tables = [
            "trend_briefs",
            "content_plans",
            "draft_assets",
            "critique_results",
            "publish_receipts",
            "verification_reports",
        ]
        stats = {}
        for table in tables:
            cursor = conn.execute(
                f"SELECT COUNT(*) as cnt FROM {table}"  # nosec B608 - table from fixed list
            )
            stats[table] = cursor.fetchone()["cnt"]
        return stats


if __name__ == "__main__":
    # CLI for manual init
    init_db()
    print(f"Database initialized at {DB_PATH}")
    print(f"Stats: {get_db_stats()}")
