"""
Content Engine V1 — Metrics & Observability

Aggregates SQLite telemetry across runs for the `stats` CLI subcommand.
Provides pipeline performance summary, pass rates, retry counts, critique scores,
top source platforms, and outbox queue/published counts.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from src.storage.db import DB_PATH, DEDUP_WINDOW_DAYS


# Use a function to get the current DB_PATH dynamically (for test isolation)
def _get_db_path() -> Path:
    """Get the current DB_PATH dynamically (for test isolation)."""
    return DB_PATH


def get_connection() -> sqlite3.Connection:
    """Get a SQLite connection with row factory."""
    db_path = _get_db_path()
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    return conn


def get_pipeline_summary() -> dict[str, Any]:
    """
    Get comprehensive pipeline performance summary across all runs.
    """
    with get_connection() as conn:
        summary: dict[str, Any] = {}

        # Total runs (content_plans)
        total_runs_row = conn.execute(
            "SELECT COUNT(*) as cnt FROM content_plans"
        ).fetchone()
        summary["total_runs"] = total_runs_row["cnt"] if total_runs_row else 0

        # Pass rate: COMPLETED (has verification reports with verified=1) vs FAILED_CRITIQUE
        # A run is COMPLETED if it has at least one verified publish receipt
        completed_runs_row = conn.execute(
            """
            SELECT COUNT(DISTINCT cp.id) as cnt
            FROM content_plans cp
            JOIN draft_assets da ON da.content_plan_id = cp.id
            JOIN publish_receipts pr ON pr.draft_id = da.id
            JOIN verification_reports vr ON vr.publish_receipt_id = pr.id
            WHERE vr.verified = 1
            """
        ).fetchone()
        completed_runs = completed_runs_row["cnt"] if completed_runs_row else 0

        # FAILED_CRITIQUE runs: content plans that have critique results but no verified publications
        failed_critique_runs_row = conn.execute(
            """
            SELECT COUNT(DISTINCT cp.id) as cnt
            FROM content_plans cp
            JOIN draft_assets da ON da.content_plan_id = cp.id
            JOIN critique_results cr ON cr.draft_id = da.id
            LEFT JOIN publish_receipts pr ON pr.draft_id = da.id
            LEFT JOIN verification_reports vr ON vr.publish_receipt_id = pr.id AND vr.verified = 1
            WHERE vr.id IS NULL
            """
        ).fetchone()
        failed_critique_runs = (
            failed_critique_runs_row["cnt"] if failed_critique_runs_row else 0
        )

        summary["completed_runs"] = completed_runs
        summary["failed_critique_runs"] = failed_critique_runs
        total_measured = completed_runs + failed_critique_runs
        summary["pass_rate_pct"] = (
            round((completed_runs / total_measured * 100), 1)
            if total_measured > 0
            else 0.0
        )

        # Average retry count (from critique_results)
        avg_retry_row = conn.execute(
            "SELECT AVG(retry_count) as avg_retry FROM critique_results WHERE retry_count > 0"
        ).fetchone()
        summary["avg_retry_count"] = (
            round(avg_retry_row["avg_retry"], 2)
            if avg_retry_row and avg_retry_row["avg_retry"]
            else 0.0
        )

        # Average critique sub-scores
        score_cols = ["grounding", "fluff", "length", "tone", "factuality"]
        score_breakdown: dict[str, float] = {}
        for col in score_cols:
            row = conn.execute(
                f"""
                SELECT AVG(json_extract(score_breakdown, '$.{col}')) as avg_score
                FROM critique_results
                WHERE json_extract(score_breakdown, '$.{col}') IS NOT NULL
                """  # nosec B608 - col from fixed list
            ).fetchone()
            score_breakdown[col] = (
                round(row["avg_score"], 2)
                if row and row["avg_score"] is not None
                else 0.0
            )
        summary["avg_critique_scores"] = score_breakdown

        # Top source platforms
        platform_rows = conn.execute(
            "SELECT source_platform, COUNT(*) as cnt FROM trend_briefs GROUP BY source_platform ORDER BY cnt DESC"
        ).fetchall()
        summary["top_source_platforms"] = {
            row["source_platform"]: row["cnt"] for row in platform_rows
        }

        # Outbox queue vs published counts
        outbox_rows = conn.execute(
            """
            SELECT
                json_extract(raw_response, '$.status') as status,
                COUNT(*) as cnt
            FROM publish_receipts
            GROUP BY json_extract(raw_response, '$.status')
            """
        ).fetchall()
        outbox_stats: dict[str, int] = {}
        for row in outbox_rows:
            status = row["status"] or "unknown"
            outbox_stats[status] = row["cnt"]
        summary["outbox"] = outbox_stats

        # Recent runs (last 10) with status
        recent_rows = conn.execute(
            """
            SELECT
                cp.id,
                cp.created_at,
                cp.angle,
                COUNT(DISTINCT da.id) as draft_count,
                MAX(cr.passed) as last_critique_passed,
                MAX(cr.retry_count) as max_retry,
                COUNT(DISTINCT pr.id) as published_count,
                COUNT(DISTINCT vr.id) FILTER (WHERE vr.verified = 1) as verified_count
            FROM content_plans cp
            LEFT JOIN draft_assets da ON da.content_plan_id = cp.id
            LEFT JOIN critique_results cr ON cr.draft_id = da.id
            LEFT JOIN publish_receipts pr ON pr.draft_id = da.id
            LEFT JOIN verification_reports vr ON vr.publish_receipt_id = pr.id
            GROUP BY cp.id
            ORDER BY cp.created_at DESC
            LIMIT 10
            """
        ).fetchall()
        recent_runs = []
        for row in recent_rows:
            r = dict(row)
            if r["verified_count"] > 0:
                status = "COMPLETED"
            elif r["published_count"] > 0:
                status = "PUBLISHED_UNVERIFIED"
            elif r["last_critique_passed"] is not None:
                status = "PASS" if r["last_critique_passed"] else "FAILED_CRITIQUE"
                if r["max_retry"]:
                    status += f" (retries={r['max_retry']})"
            else:
                status = "NO_CRITIQUE"
            recent_runs.append(
                {
                    "run_id": r["id"][:12],
                    "created_at": r["created_at"],
                    "status": status,
                    "topic": r["angle"][:60] + ("..." if len(r["angle"]) > 60 else ""),
                    "drafts": r["draft_count"],
                    "published": r["published_count"],
                    "verified": r["verified_count"],
                }
            )
        summary["recent_runs"] = recent_runs

        return summary


def get_dedup_window_start() -> datetime:
    """Get the datetime threshold for deduplication window."""
    return datetime.now(UTC) - timedelta(days=DEDUP_WINDOW_DAYS)


def check_dedup_exists(source_url: str, title: str) -> bool:
    """
    Check if a TrendBrief with the same source_url or title exists within the deduplication window
    AND has already been processed into a ContentPlan.
    Returns True if duplicate found (should skip).
    """
    window_start = get_dedup_window_start().isoformat()
    with get_connection() as conn:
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


def purge_dry_runs() -> dict[str, int]:
    """
    Delete legacy --dry-run / mock receipts from SQLite.
    Removes:
    - content_plans with 'DRY_RUN' in errors or specific mock plan IDs
    - Associated draft_assets, critique_results, publish_receipts, verification_reports
    - trend_briefs that are only linked to purged plans
    Returns count of deleted rows per table.
    """
    deleted_counts: dict[str, int] = {}

    with get_connection() as conn:
        # Find plan IDs to purge: those with DRY_RUN in trend_brief raw_json or specific mock patterns
        # Also catch the specific mock pattern: "Plan: b2a7f37a4dd4" or raw_response with mock indicators
        plan_rows = conn.execute(
            """
            SELECT cp.id FROM content_plans cp
            JOIN trend_briefs tb ON tb.content_hash = cp.trend_brief_hash
            WHERE tb.raw_json LIKE '%DRY_RUN%'
               OR cp.angle LIKE '%DRY_RUN%'
               OR cp.id LIKE 'b2a7f37a4dd4%'
            """
        ).fetchall()
        plan_ids = [row["id"] for row in plan_rows]

        if not plan_ids:
            return {
                table: 0
                for table in [
                    "verification_reports",
                    "publish_receipts",
                    "critique_results",
                    "draft_assets",
                    "content_plans",
                    "trend_briefs",
                ]
            }

        placeholders = ",".join("?" for _ in plan_ids)

        # Delete in reverse FK order
        # verification_reports
        cursor = conn.execute(
            f"""
            DELETE FROM verification_reports
            WHERE publish_receipt_id IN (
                SELECT id FROM publish_receipts WHERE draft_id IN (
                    SELECT id FROM draft_assets WHERE content_plan_id IN ({placeholders})
                )
            )
            """  # nosec B608 - placeholders from fixed list length
            ,
            plan_ids,
        )
        deleted_counts["verification_reports"] = cursor.rowcount

        # publish_receipts
        cursor = conn.execute(
            f"""
            DELETE FROM publish_receipts
            WHERE draft_id IN (SELECT id FROM draft_assets WHERE content_plan_id IN ({placeholders}))
            """  # nosec B608 - placeholders from fixed list length
            ,
            plan_ids,
        )
        deleted_counts["publish_receipts"] = cursor.rowcount

        # critique_results
        cursor = conn.execute(
            f"""
            DELETE FROM critique_results
            WHERE draft_id IN (SELECT id FROM draft_assets WHERE content_plan_id IN ({placeholders}))
            """  # nosec B608 - placeholders from fixed list length
            ,
            plan_ids,
        )
        deleted_counts["critique_results"] = cursor.rowcount

        # draft_assets
        cursor = conn.execute(
            f"DELETE FROM draft_assets WHERE content_plan_id IN ({placeholders})"  # nosec B608
            ,
            plan_ids,
        )
        deleted_counts["draft_assets"] = cursor.rowcount

        # content_plans
        cursor = conn.execute(
            f"DELETE FROM content_plans WHERE id IN ({placeholders})"  # nosec B608
            ,
            plan_ids,
        )
        deleted_counts["content_plans"] = cursor.rowcount

        # trend_briefs that are now orphaned (not referenced by any content_plan)
        cursor = conn.execute(
            """
            DELETE FROM trend_briefs
            WHERE content_hash NOT IN (SELECT trend_brief_hash FROM content_plans)
            """
        )
        deleted_counts["trend_briefs"] = cursor.rowcount

        conn.commit()

    return deleted_counts


if __name__ == "__main__":
    # CLI for manual testing
    import sys

    if len(sys.argv) > 1 and sys.argv[1] == "purge":
        result = purge_dry_runs()
        print("Purged dry-run records:")
        for table, count in result.items():
            print(f"  {table}: {count}")
    else:
        summary = get_pipeline_summary()
        print(json.dumps(summary, indent=2, default=str))
