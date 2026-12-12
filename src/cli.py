"""
Content Engine V1 — CLI Inspector & Exporter

Commands:
  inspect [--run-id <id>]   Show full run: metadata, TrendBrief, all drafts, critique feedback, anti-slop violations
  history [--limit N]       List recent runs (run_id, status, topic, drafts, critique, published)
  export [--run-id <id>] [--out drafts/]  Export drafts to Markdown files for human review
  outbox                    List queued/published receipts from SQLite (local queue + live)
  stats                     Pipeline performance summary (pass rate, retries, critique scores, sources, outbox)
  purge-dry-runs            Delete legacy --dry-run / mock receipts from SQLite
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from src.storage.db import get_connection
from src.utils.metrics import get_pipeline_summary, purge_dry_runs


def _safe_print(text: str) -> None:
    """Print text, replacing chars that can't be encoded."""
    try:
        print(text)
    except UnicodeEncodeError:
        # Replace unencodable chars
        print(
            text.encode(sys.stdout.encoding, errors="replace").decode(
                sys.stdout.encoding
            )
        )


def _get_latest_run_id(conn) -> str | None:
    """Get the latest content plan ID (which equals run_id)."""
    row = conn.execute(
        "SELECT id FROM content_plans ORDER BY created_at DESC LIMIT 1"
    ).fetchone()
    return row["id"] if row else None


def _get_run_data(conn, run_id: str) -> dict[str, Any] | None:
    """Get all data for a specific run (content plan ID)."""
    # Get content plan
    plan_row = conn.execute(
        "SELECT * FROM content_plans WHERE id = ?", (run_id,)
    ).fetchone()
    if not plan_row:
        return None

    plan = dict(plan_row)
    plan["target_platforms"] = json.loads(plan["target_platforms"])
    plan["key_points"] = json.loads(plan["key_points"])

    # Get trend brief
    tb_row = conn.execute(
        "SELECT raw_json FROM trend_briefs WHERE content_hash = ?",
        (plan["trend_brief_hash"],),
    ).fetchone()
    trend_brief = json.loads(tb_row["raw_json"]) if tb_row else None
    # engagement_signals is already a dict from the model dump, no need to parse again

    # Get drafts for this plan
    draft_rows = conn.execute(
        "SELECT * FROM draft_assets WHERE content_plan_id = ? ORDER BY version DESC",
        (run_id,),
    ).fetchall()
    drafts = []
    for dr in draft_rows:
        d = dict(dr)
        d["media_paths"] = json.loads(d["media_paths"])
        # Get critique results for this draft
        cr_rows = conn.execute(
            "SELECT * FROM critique_results WHERE draft_id = ? ORDER BY id ASC",
            (d["id"],),
        ).fetchall()
        critiques = []
        for cr in cr_rows:
            c = dict(cr)
            c["issues"] = json.loads(c["issues"])
            c["score_breakdown"] = json.loads(c["score_breakdown"])
            critiques.append(c)
        d["critiques"] = critiques
        drafts.append(d)

    # Get publish receipts
    receipt_rows = (
        conn.execute(
            "SELECT * FROM publish_receipts WHERE draft_id IN ({})".format(  # nosec B608
                ",".join("?" for _ in drafts)
            ),
            [d["id"] for d in drafts],
        ).fetchall()
        if drafts
        else []
    )
    receipts = [dict(r) for r in receipt_rows]
    for r in receipts:
        r["raw_response"] = json.loads(r["raw_response"])

    # Get verification reports
    verification_rows = (
        conn.execute(
            "SELECT * FROM verification_reports WHERE publish_receipt_id IN ({})".format(  # nosec B608
                ",".join("?" for _ in receipts)
            ),
            [r["id"] for r in receipts],
        ).fetchall()
        if receipts
        else []
    )
    verifications = [dict(v) for v in verification_rows]

    return {
        "run_id": run_id,
        "content_plan": plan,
        "trend_brief": trend_brief,
        "drafts": drafts,
        "publish_receipts": receipts,
        "verifications": verifications,
    }


def cmd_inspect(args: argparse.Namespace) -> int:
    """Show full run details: metadata, TrendBrief, all drafts, critique feedback, anti-slop violations."""
    conn = get_connection()
    try:
        run_id = args.run_id or _get_latest_run_id(conn)
        if not run_id:
            _safe_print("No runs found in database.")
            return 1

        data = _get_run_data(conn, run_id)
        if not data:
            _safe_print(f"Run not found: {run_id}")
            return 1

        plan = data["content_plan"]
        trend_brief = data["trend_brief"]
        drafts = data["drafts"]
        receipts = data["publish_receipts"]
        verifications = data["verifications"]

        _safe_print("=" * 70)
        _safe_print(f"RUN INSPECTION: {run_id}")
        _safe_print("=" * 70)
        _safe_print(f"  Created:      {plan['created_at']}")
        _safe_print(f"  Angle:        {plan['angle']}")
        _safe_print(f"  Platforms:    {', '.join(plan['target_platforms'])}")
        _safe_print(f"  Priority:     {plan['priority']}")
        _safe_print(f"  Key Points:   {len(plan['key_points'])} points")
        _safe_print("")

        if trend_brief:
            _safe_print("-" * 70)
            _safe_print("SELECTED TREND BRIEF:")
            _safe_print("-" * 70)
            _safe_print(f"  Title:       {trend_brief['title']}")
            _safe_print(
                f"  Source:      {trend_brief['source_platform']} -- {trend_brief['source_url']}"
            )
            _safe_print(f"  Author:      {trend_brief.get('author', 'N/A')}")
            _safe_print(f"  Published:   {trend_brief.get('published_at', 'N/A')}")
            _safe_print(f"  Engagement:  {trend_brief['engagement_signals']}")
            _safe_print(f"  Summary:     {trend_brief['summary'][:500]}...")
            _safe_print("")

        if drafts:
            _safe_print("-" * 70)
            _safe_print(f"DRAFTS ({len(drafts)} total):")
            _safe_print("-" * 70)
            for draft in drafts:
                platform = draft["platform"]
                content_type = draft["content_type"]
                version = draft["version"]
                char_count = draft["character_count"]
                critiques = draft.get("critiques", [])

                _safe_print(
                    f"\n  [{platform.upper()}] v{version} ({content_type}) -- {char_count} chars"
                )
                _safe_print(f"  Draft ID: {draft['id']}")

                if draft.get("critique_feedback"):
                    _safe_print(
                        f"  Critique Feedback: {draft['critique_feedback'][:200]}..."
                    )

                _safe_print("\n  TEXT:")
                _safe_print(f"  {'-' * 66}")
                for line in draft["text"].split("\n"):
                    _safe_print(f"  {line}")
                _safe_print(f"  {'-' * 66}")

                if critiques:
                    _safe_print(f"  CRITIQUE HISTORY ({len(critiques)} attempts):")
                    for i, cr in enumerate(critiques, 1):
                        status = "PASS" if cr["passed"] else "FAIL"
                        _safe_print(
                            f"    Attempt {i}: {status} (retry_count={cr['retry_count']})"
                        )
                        _safe_print(f"      Scores: {cr['score_breakdown']}")
                        issues = cr["issues"]
                        if issues:
                            # Highlight anti-slop violations
                            anti_slop_issues = [
                                iss
                                for iss in issues
                                if "anti_slop" in iss.lower()
                                or "cliché" in iss.lower()
                                or "buzzword" in iss.lower()
                                or "emoji" in iss.lower()
                                or "hashtag" in iss.lower()
                                or "broetry" in iss.lower()
                                or "concrete anchor" in iss.lower()
                                or "char limit" in iss.lower()
                                or "contrast" in iss.lower()
                            ]
                            if anti_slop_issues:
                                _safe_print("      [ANTI-SLOP VIOLATIONS]:")
                                for iss in anti_slop_issues:
                                    _safe_print(f"        - {iss}")
                            other_issues = [
                                iss for iss in issues if iss not in anti_slop_issues
                            ]
                            if other_issues:
                                _safe_print("      Issues:")
                                for iss in other_issues:
                                    _safe_print(f"        - {iss}")
                        _safe_print(
                            f"      Feedback: {cr['feedback_summary'][:200]}..."
                        )
                        _safe_print("")

        if receipts:
            _safe_print("-" * 70)
            _safe_print(f"PUBLISH RECEIPTS ({len(receipts)}):")
            _safe_print("-" * 70)
            for r in receipts:
                _safe_print(f"  {r['platform']}: {r['post_url']} (ID: {r['post_id']})")

        if verifications:
            _safe_print("-" * 70)
            _safe_print(f"VERIFICATIONS ({len(verifications)}):")
            _safe_print("-" * 70)
            for v in verifications:
                status = "[VERIFIED]" if v["verified"] else "[FAILED]"
                _safe_print(
                    f"  {status} -- HTTP {v['http_status']}, Match: {'Y' if v['content_match'] else 'N'}, Latency: {v['latency_ms']}ms"
                )

        return 0
    finally:
        conn.close()


def cmd_history(args: argparse.Namespace) -> int:
    """List recent workflow runs with status."""
    conn = get_connection()
    try:
        rows = conn.execute(
            """
            SELECT
                cp.id as run_id,
                cp.angle,
                cp.created_at,
                cp.target_platforms,
                COUNT(da.id) as draft_count,
                MAX(cr.passed) as last_critique_passed,
                MAX(cr.retry_count) as max_retry,
                COUNT(pr.id) as published_count
            FROM content_plans cp
            LEFT JOIN draft_assets da ON da.content_plan_id = cp.id
            LEFT JOIN critique_results cr ON cr.draft_id = da.id
            LEFT JOIN publish_receipts pr ON pr.draft_id = da.id
            GROUP BY cp.id
            ORDER BY cp.created_at DESC
            LIMIT ?
            """,
            (args.limit,),
        ).fetchall()

        if not rows:
            _safe_print("No workflow runs found.")
            return 0

        _safe_print(f"RECENT RUNS (last {len(rows)}):")
        _safe_print("=" * 100)
        for row in rows:
            r = dict(row)
            target_platforms = json.loads(r["target_platforms"])

            # Determine status
            if r["published_count"] > 0:
                status = "PUBLISHED"
            elif r["last_critique_passed"] is not None:
                status = "PASS" if r["last_critique_passed"] else "FAILED_CRITIQUE"
                if r["max_retry"]:
                    status += f" (retries={r['max_retry']})"
            else:
                status = "NO_CRITIQUE"

            # Topic from angle (first 50 chars)
            topic = r["angle"][:50] + ("..." if len(r["angle"]) > 50 else "")

            _safe_print(f"  {r['created_at']}  {r['run_id'][:12]}  {status}")
            _safe_print(f"    Topic: {topic}")
            _safe_print(
                f"    Platforms: {', '.join(target_platforms)}  Drafts: {r['draft_count']}  Published: {r['published_count']}"
            )
            _safe_print("")

        return 0
    finally:
        conn.close()


def _export_draft_to_markdown(draft: dict, trend_brief: dict | None, plan: dict) -> str:
    """Generate a clean Markdown file for a draft."""
    platform = draft["platform"]
    content_type = draft["content_type"]
    version = draft["version"]
    char_count = draft["character_count"]
    text = draft["text"]
    critique_feedback = draft.get("critique_feedback")
    critiques = draft.get("critiques", [])

    lines = []
    lines.append(f"# {platform.upper()} Draft — v{version}")
    lines.append("")
    lines.append(f"**Run ID:** {plan['id']}")
    lines.append(f"**Trend:** {trend_brief['title'] if trend_brief else 'Unknown'}")
    lines.append(f"**Angle:** {plan['angle']}")
    lines.append(f"**Platform:** {platform} ({content_type})")
    lines.append(f"**Character Count:** {char_count}")
    lines.append(f"**Version:** {version}")
    lines.append(f"**Created:** {draft['created_at']}")
    lines.append("")

    if critique_feedback:
        lines.append(f"> **Critique Feedback:** {critique_feedback}")
        lines.append("")

    lines.append("## Content")
    lines.append("")
    lines.append(text)
    lines.append("")

    if critiques:
        lines.append("## Critique History")
        lines.append("")
        for i, cr in enumerate(critiques, 1):
            status = "✅ PASS" if cr["passed"] else "❌ FAIL"
            lines.append(
                f"### Attempt {i} — {status} (retry_count={cr['retry_count']})"
            )
            lines.append("")
            lines.append(f"**Scores:** {cr['score_breakdown']}")
            lines.append("")
            if cr["issues"]:
                lines.append("**Issues:**")
                for iss in cr["issues"]:
                    lines.append(f"- {iss}")
                lines.append("")
            lines.append(f"**Feedback:** {cr['feedback_summary']}")
            lines.append("")

    return "\n".join(lines)


def cmd_export(args: argparse.Namespace) -> int:
    """Export drafts to Markdown files for human review."""
    conn = get_connection()
    try:
        run_id = args.run_id or _get_latest_run_id(conn)
        if not run_id:
            print("No runs found in database.")
            return 1

        data = _get_run_data(conn, run_id)
        if not data:
            _safe_print(f"Run not found: {run_id}")
            return 1

        plan = data["content_plan"]
        trend_brief = data["trend_brief"]
        drafts = data["drafts"]

        if not drafts:
            _safe_print("No drafts to export.")
            return 0

        out_dir = Path(args.out or f"drafts/{run_id}")
        out_dir.mkdir(parents=True, exist_ok=True)

        exported = 0
        for draft in drafts:
            platform = draft["platform"]
            version = draft["version"]
            filename = f"{run_id}_{platform}_v{version}.md"
            filepath = out_dir / filename

            markdown = _export_draft_to_markdown(draft, trend_brief, plan)
            filepath.write_text(markdown, encoding="utf-8")
            _safe_print(f"  Exported: {filepath}")
            exported += 1

        _safe_print(f"\nExported {exported} draft(s) to {out_dir}")
        return 0
    finally:
        conn.close()


def cmd_outbox(args: argparse.Namespace) -> int:
    """List queued/published receipts from SQLite (local queue + live)."""
    conn = get_connection()
    try:
        # Get all publish receipts with draft/platform info
        rows = conn.execute(
            """
            SELECT
                pr.id as receipt_id,
                pr.draft_id,
                pr.platform,
                pr.post_id,
                pr.post_url,
                pr.published_at,
                pr.raw_response,
                da.platform as draft_platform,
                da.version as draft_version,
                da.content_type,
                cp.id as plan_id,
                cp.angle
            FROM publish_receipts pr
            JOIN draft_assets da ON da.id = pr.draft_id
            JOIN content_plans cp ON cp.id = da.content_plan_id
            ORDER BY pr.published_at DESC
            LIMIT ?
            """,
            (args.limit,),
        ).fetchall()

        if not rows:
            _safe_print("No publish receipts found in outbox.")
            return 0

        _safe_print(f"OUTBOX ({len(rows)} receipts):")
        _safe_print("=" * 100)

        for row in rows:
            r = dict(row)
            raw = json.loads(r["raw_response"])
            status = raw.get("status", "unknown")
            mode = raw.get("publisher_mode", raw.get("mode", "unknown"))

            # Status indicator
            if status == "published":
                status_icon = "✅ LIVE"
            elif status == "queued":
                status_icon = "📋 QUEUED"
            elif status == "failed":
                status_icon = "❌ FAILED"
            else:
                status_icon = "❓ UNKNOWN"

            _safe_print(
                f"\n  {status_icon}  {r['platform'].upper()}  v{r['draft_version']}  ({r['content_type']})"
            )
            _safe_print(
                f"    Receipt ID: {r['receipt_id'][:12]}  Draft ID: {r['draft_id'][:12]}  Plan: {r['plan_id'][:12]}"
            )
            _safe_print(f"    Post ID:    {r['post_id']}")
            _safe_print(f"    Post URL:   {r['post_url']}")
            _safe_print(f"    Published:  {r['published_at']}")
            _safe_print(f"    Mode:       {mode}")
            _safe_print(
                f"    Angle:      {r['angle'][:80]}{'...' if len(r['angle']) > 80 else ''}"
            )

            # Show error if failed
            if status == "failed":
                error = raw.get("error", "Unknown error")
                _safe_print(f"    Error:      {error}")

            # Show outbox file if queued
            if status == "queued":
                outbox_file = raw.get("outbox_file")
                if outbox_file:
                    _safe_print(f"    Queued at:  {outbox_file}")

        return 0
    finally:
        conn.close()


def cmd_stats(args: argparse.Namespace) -> int:
    """Show pipeline performance summary."""
    summary = get_pipeline_summary()

    _safe_print("CONTENT ENGINE V1 — PIPELINE PERFORMANCE")
    _safe_print("=" * 60)

    # Overview
    _safe_print(f"Total Runs:          {summary['total_runs']}")
    _safe_print(f"Completed:           {summary['completed_runs']}")
    _safe_print(f"Failed (Critique):   {summary['failed_critique_runs']}")
    _safe_print(f"Pass Rate:           {summary['pass_rate_pct']:.1f}%")
    _safe_print(f"Avg Retry Count:     {summary['avg_retry_count']:.2f}")
    _safe_print("")

    # Critique sub-scores
    _safe_print("AVG CRITIQUE SCORES:")
    _safe_print("-" * 60)
    for metric, score in summary["avg_critique_scores"].items():
        _safe_print(f"  {metric:<15} {score:.2f}")
    _safe_print("")

    # Top source platforms
    _safe_print("TOP SOURCE PLATFORMS:")
    _safe_print("-" * 60)
    for platform, count in summary["top_source_platforms"].items():
        _safe_print(f"  {platform:<15} {count}")
    _safe_print("")

    # Outbox
    _safe_print("OUTBOX STATUS:")
    _safe_print("-" * 60)
    for status, count in summary["outbox"].items():
        _safe_print(f"  {status:<15} {count}")
    _safe_print("")

    # Recent runs
    _safe_print("RECENT RUNS (last 10):")
    _safe_print("-" * 60)
    for run in summary["recent_runs"]:
        _safe_print(f"  {run['created_at']}  {run['run_id']}  {run['status']}")
        _safe_print(f"    Topic: {run['topic']}")
        _safe_print(
            f"    Drafts: {run['drafts']}  Published: {run['published']}  Verified: {run['verified']}"
        )
        _safe_print("")

    return 0


def cmd_purge_dry_runs(args: argparse.Namespace) -> int:
    """Delete legacy --dry-run / mock receipts from SQLite."""
    _safe_print("Purging legacy dry-run records...")
    deleted = purge_dry_runs()

    total = sum(deleted.values())
    if total == 0:
        _safe_print("No dry-run records found to purge.")
        return 0

    _safe_print(f"Deleted {total} records total:")
    for table, count in deleted.items():
        if count > 0:
            _safe_print(f"  {table}: {count}")

    _safe_print("\nOutbox and stats are now clean.")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Content Engine V1 CLI Inspector & Exporter"
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    # inspect
    p_inspect = subparsers.add_parser(
        "inspect", help="Show full run details (defaults to latest run)"
    )
    p_inspect.add_argument(
        "--run-id", help="Run ID (content plan ID), defaults to latest"
    )
    p_inspect.set_defaults(func=cmd_inspect)

    # history
    p_history = subparsers.add_parser("history", help="List recent workflow runs")
    p_history.add_argument(
        "--limit", type=int, default=10, help="Number of runs to show (default: 10)"
    )
    p_history.set_defaults(func=cmd_history)

    # export
    p_export = subparsers.add_parser("export", help="Export drafts to Markdown files")
    p_export.add_argument(
        "--run-id", help="Run ID (content plan ID), defaults to latest"
    )
    p_export.add_argument("--out", help="Output directory (default: drafts/<run_id>/)")
    p_export.set_defaults(func=cmd_export)

    # outbox
    p_outbox = subparsers.add_parser(
        "outbox", help="List queued/published receipts from SQLite"
    )
    p_outbox.add_argument(
        "--limit", type=int, default=20, help="Number of receipts to show (default: 20)"
    )
    p_outbox.set_defaults(func=cmd_outbox)

    # stats
    p_stats = subparsers.add_parser("stats", help="Show pipeline performance summary")
    p_stats.set_defaults(func=cmd_stats)

    # purge-dry-runs
    p_purge = subparsers.add_parser(
        "purge-dry-runs", help="Delete legacy --dry-run / mock receipts from SQLite"
    )
    p_purge.set_defaults(func=cmd_purge_dry_runs)

    args = parser.parse_args()
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
