---
name: content-engine-operator
version: "1.0.0"
description: "Operate Content Engine V1 — trigger runs, inspect outbox, check stats, purge dry-runs"
author: "Content Engine V1"
license: "MIT"
homepage: "https://github.com/your-org/content-engine-v1"
tags: ["content", "automation", "linkedin", "x", "pipeline", "ai-engineering"]
---

# Content Engine Operator Skill

This skill allows Hermes to operate the Content Engine V1 pipeline: trigger daily runs (dry-run or live), inspect the outbox of queued/published posts, check pipeline performance stats, and clean up legacy dry-run data.

## Prerequisites

- Content Engine V1 repository cloned at a known path (configured via `CONTENT_ENGINE_ROOT` env var or discovered via `pwd`)
- `uv` installed and in PATH
- For live runs: LiteLLM proxy running at `http://127.0.0.1:4000` with API keys configured

## Environment Variables

| Variable | Required | Default | Description |
|----------|----------|---------|-------------|
| `CONTENT_ENGINE_ROOT` | No | Auto-detect | Root directory of Content Engine V1 repo |
| `LITELLM_BASE_URL` | For live runs | `http://127.0.0.1:4000/v1` | LiteLLM proxy URL |
| `LITELLM_MASTER_KEY` | For live runs | (from Windows User env) | LiteLLM master key |
| `DEDUP_WINDOW_DAYS` | No | `7` | Deduplication window for topic cooldown |

## Actions

### `trigger_run`

Execute the Content Engine V1 workflow.

**Parameters:**

| Parameter | Type | Required | Default | Description |
|-----------|------|----------|---------|-------------|
| `mode` | `dry-run` \| `live` | No | `dry-run` | Run mode. `dry-run` uses mocks, zero network. `live` requires LiteLLM. |
| `timeout_seconds` | integer | No | `300` | Max execution time |

**Returns:**

```json
{
  "success": true,
  "mode": "dry-run",
  "run_id": "a1b2c3d4e5f6",
  "final_node": "COMPLETED",
  "trends_researched": 5,
  "content_plan": "LangGraph v0.3: Conditional edges...",
  "drafts_generated": 2,
  "critique_passed": true,
  "retry_count": 0,
  "published": 2,
  "verified": 2,
  "duration_seconds": 45.2,
  "errors": []
}
```

**Example Hermes invocation:**
```
Hermes, trigger a dry-run of the content engine
Hermes, run the content engine live
```

---

### `inspect_outbox`

List queued and published posts from the outbox (SQLite + local queue files).

**Parameters:**

| Parameter | Type | Required | Default | Description |
|-----------|------|----------|---------|-------------|
| `limit` | integer | No | `20` | Max receipts to return |
| `status` | `all` \| `queued` \| `published` \| `failed` | No | `all` | Filter by status |

**Returns:**

```json
{
  "receipts": [
    {
      "receipt_id": "linkedin_17d9d55a4a94",
      "platform": "linkedin",
      "status": "queued",
      "post_id": "local_queue_17d9d55a4a94",
      "post_url": "file:///outbox/linkedin_17d9d55a4a94.json",
      "published_at": "2026-12-05T08:30:15Z",
      "plan_id": "a1b2c3d4e5f6",
      "angle": "LangGraph v0.3: Conditional edges...",
      "outbox_file": "outbox/linkedin_17d9d55a4a94.json"
    },
    {
      "receipt_id": "linkedin_3ac35cd6fcd1",
      "platform": "linkedin",
      "status": "published",
      "post_id": "urn:li:share:abc123",
      "post_url": "https://linkedin.com/feed/update/urn:li:share:abc123",
      "published_at": "2026-12-04T08:15:22Z",
      "plan_id": "f6e5d4c3b2a1",
      "angle": "Nemotron 3 Ultra benchmarks..."
    }
  ],
  "total": 15
}
```

**Example Hermes invocation:**
```
Hermes, show me the content engine outbox
Hermes, list queued LinkedIn posts
```

---

### `check_stats`

Display pipeline performance dashboard (pass rates, retry counts, critique scores, source mix, outbox status).

**Parameters:** None

**Returns:**

```json
{
  "total_runs": 42,
  "completed_runs": 38,
  "failed_critique_runs": 4,
  "pass_rate_pct": 90.5,
  "avg_retry_count": 0.73,
  "avg_critique_scores": {
    "grounding": 0.87,
    "fluff": 0.92,
    "length": 0.95,
    "tone": 0.89,
    "factuality": 0.91
  },
  "top_source_platforms": {
    "arxiv": 18,
    "hackernews": 12,
    "blog": 8,
    "reddit": 4
  },
  "outbox": {
    "queued": 12,
    "published": 26,
    "failed": 2
  },
  "recent_runs": [
    {
      "run_id": "a1b2c3d4e5f6",
      "created_at": "2026-12-05T08:30:15Z",
      "status": "COMPLETED",
      "topic": "LangGraph v0.3: Conditional edges and human-in-the-loop...",
      "drafts": 2,
      "published": 2,
      "verified": 2
    }
  ]
}
```

**Example Hermes invocation:**
```
Hermes, show content engine stats
Hermes, how is the pipeline performing?
```

---

### `purge_dry_runs`

Delete legacy `--dry-run` / mock receipts from SQLite so `outbox` and `stats` stay clean.

**Parameters:**

| Parameter | Type | Required | Default | Description |
|-----------|------|----------|---------|-------------|
| `confirm` | boolean | Yes | — | Must be `true` to execute (safety) |

**Returns:**

```json
{
  "success": true,
  "deleted": {
    "verification_reports": 0,
    "publish_receipts": 8,
    "critique_results": 12,
    "draft_assets": 16,
    "content_plans": 4,
    "trend_briefs": 4
  },
  "total_deleted": 44
}
```

**Example Hermes invocation:**
```
Hermes, purge dry-run data from content engine (confirm: true)
```

---

### `inspect_run`

Show full details of a specific run (or latest): trend brief, all draft versions, critique history, receipts, verifications.

**Parameters:**

| Parameter | Type | Required | Default | Description |
|-----------|------|----------|---------|-------------|
| `run_id` | string | No | `latest` | Content plan ID (run ID) |

**Returns:** Full run inspection data (matches `uv run python -m src.cli inspect` output)

**Example Hermes invocation:**
```
Hermes, inspect the latest content engine run
Hermes, show me run a1b2c3d4e5f6 details
```

---

## Implementation Notes

All actions delegate to the Content Engine V1 CLI (`uv run python -m src.cli <command>`) or workflow entrypoint (`uv run python -m src.graph.workflow`). The skill runs commands in the `CONTENT_ENGINE_ROOT` directory.

**No direct database access** — all operations go through the established CLI interface, ensuring consistency with manual usage.

## Security

- No credentials stored in skill
- Live runs require LiteLLM proxy with keys in Windows User env vars (not in repo)
- `purge_dry_runs` requires explicit confirmation
- Read-only actions (`inspect_outbox`, `check_stats`, `inspect_run`) have no side effects

## Version History

- `1.0.0` — Initial release with 5 actions matching Day 6 deliverables