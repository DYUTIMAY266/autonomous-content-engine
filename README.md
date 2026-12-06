# Content Engine V1

**Autonomous technical content pipeline** — Researches AI/ML trends, writes grounded LinkedIn/X posts, critiques for quality, publishes, and verifies. Built for daily scheduled execution via Hermes/Windows Task Scheduler.

---

## Architecture Overview

```
┌─────────────┐     ┌──────────────┐     ┌─────────────┐     ┌────────────┐     ┌─────────────┐     ┌─────────────┐
│  Researcher │────▶│  Supervisor  │────▶│   Creator   │────▶│   Critic   │────▶│  Publisher  │────▶│  Verifier   │
│  (multi-    │     │  (selects &  │     │  (writes    │     │  (audits   │     │  (LinkedIn/ │     │  (HTTP +    │
│   source)   │     │   plans)     │     │   drafts)   │     │  quality)  │     │   X queue)  │     │  DOM check) │
└─────────────┘     └──────────────┘     └─────────────┘     └────────────┘     └─────────────┘     └─────────────┘
       │                   │                   │                   │                   │                   │
       ▼                   ▼                   ▼                   ▼                   ▼                   ▼
  ┌─────────────────────────────────────────────────────────────────────────────────────────────────────────┐
  │                                    SQLite Ledger (data/content_engine.db)                               │
  │  trend_briefs │ content_plans │ draft_assets │ critique_results │ publish_receipts │ verification_reports │
  └─────────────────────────────────────────────────────────────────────────────────────────────────────────┘
```

**Key Properties:**
- **Deduplication**: Content-hash + 7-day URL/title window prevents repeats across daily runs
- **Quality Gate**: Critic enforces anti-slop rules, factual grounding, platform limits — max 2 retries
- **No Phantom Publishes**: Failed critiques route to `FAILED_CRITIQUE` (END), never to Publisher
- **Observability**: `uv run python -m src.cli stats` shows pass rates, retry counts, critique scores, source mix, outbox status
- **Dry-Run Default**: `uv run python -m src.graph.workflow --dry-run` runs fully offline with mocks

---

## Quick Start

```bash
# Install dependencies
uv sync

# Initialize database
uv run python -m src.storage.db

# Run end-to-end dry-run (no API keys needed)
uv run python -m src.graph.workflow --dry-run

# Inspect the latest run
uv run python -m src.cli inspect

# View pipeline performance
uv run python -m src.cli stats
```

---

## Configuration (`.env`)

Copy `.env.example` to `.env` and fill in values:

```bash
# LiteLLM Proxy (required for --live)
LITELLM_BASE_URL=http://127.0.0.1:4000/v1
# LITELLM_MASTER_KEY — set in Windows User env vars:
#   [Environment]::SetEnvironmentVariable("LITELLM_MASTER_KEY", "your-key", "User")

# Database (optional override)
DATABASE_PATH=data/content_engine.db

# Deduplication window (default 7 days)
DEDUP_WINDOW_DAYS=7

# Logging
LOG_LEVEL=INFO
```

**LiteLLM Proxy Setup** (required for `--live`):
```bash
# Install LiteLLM
uv add litellm

# Create litellm-config.yaml with your provider keys (Gemini, Groq, NVIDIA, OpenRouter)
# Then start proxy:
litellm --config litellm-config.yaml --port 4000
```

---

## CLI Commands

| Command | Description |
|---------|-------------|
| `uv run python -m src.graph.workflow --dry-run` | Full offline pipeline run (default) |
| `uv run python -m src.graph.workflow --live` | Live run (requires LiteLLM + API keys) |
| `uv run python -m src.cli inspect [--run-id ID]` | Show full run: trend, drafts, critiques, receipts |
| `uv run python -m src.cli history [--limit 10]` | List recent runs with status |
| `uv run python -m src.cli export [--run-id ID] [--out DIR]` | Export drafts to Markdown for review |
| `uv run python -m src.cli outbox [--limit 20]` | List queued/published receipts |
| `uv run python -m src.cli stats` | **Pipeline dashboard**: pass rate, retries, scores, sources, outbox |
| `uv run python -m src.cli purge-dry-runs` | Delete legacy `--dry-run`/mock receipts from SQLite |

### Example: `stats` Output

```
CONTENT ENGINE V1 — PIPELINE PERFORMANCE
============================================================
Total Runs:          42
Completed:           38
Failed (Critique):   4
Pass Rate:           90.5%
Avg Retry Count:     0.73

AVG CRITIQUE SCORES:
------------------------------------------------------------
  grounding          0.87
  fluff              0.92
  length             0.95
  tone               0.89
  factuality         0.91

TOP SOURCE PLATFORMS:
------------------------------------------------------------
  arxiv              18
  hackernews         12
  blog               8
  reddit             4

OUTBOX STATUS:
------------------------------------------------------------
  queued             12
  published          26
  failed             2

RECENT RUNS (last 10):
------------------------------------------------------------
  2026-12-05T08:30:15  a1b2c3d4e5f6  COMPLETED
    Topic: LangGraph v0.3: Conditional edges and human-in-the-loop...
    Drafts: 2  Published: 2  Verified: 2
  ...
```

---

## Windows Task Scheduler Setup (Daily Automation)

### Option 1: PowerShell Wrapper (Recommended)

The `scripts/run_daily.ps1` script handles:
- LiteLLM proxy health check (`/health/liveliness` or `/v1/models`)
- Runs workflow with `--live`
- Logs timestamped stdout/stderr to `logs/run_YYYY-MM-DD.log` (auto-created, gitignored)
- Prints `stats` summary after run

**Manual test:**
```powershell
.\scripts\run_daily.ps1
```

**Schedule via Task Scheduler:**

1. Open **Task Scheduler** → **Create Basic Task**
2. Name: `Content Engine V1 Daily`
3. Trigger: **Daily** at your preferred time (e.g., 08:00 AM)
4. Action: **Start a Program**
   - Program: `powershell.exe`
   - Arguments: `-ExecutionPolicy Bypass -File "C:\Users\HP\content-engine-v1\scripts\run_daily.ps1"`
   - Start in: `C:\Users\HP\content-engine-v1`
5. Finish → Right-click task → **Properties** → **Conditions** / **Settings**:
   - Uncheck "Start only if network available" (LiteLLM is local)
   - Check "Run only if network available" if using cloud LLMs
   - Check "Allow task to be run on demand"

### Option 2: Direct `uv` Command

If you prefer not to use the wrapper:

```powershell
# Program: C:\Users\HP\.local\bin\uv.exe (or wherever uv is installed)
# Arguments: run python -m src.graph.workflow --live
# Start in: C:\Users\HP\content-engine-v1
```

> **Note**: Ensure `uv` is in system PATH or use full path. The wrapper script handles PATH resolution.

---

## Hermes Agent Skill

For AI-triggered runs via Hermes:

```
skills/content-engine-operator/SKILL.md
```

**Capabilities:**
- `trigger_run` — Execute daily pipeline (dry-run or live)
- `inspect_outbox` — List queued/published drafts
- `check_stats` — Show pipeline performance dashboard
- `purge_dry_runs` — Clean legacy mock data

Register with Hermes:
```bash
hermes skill install skills/content-engine-operator
```

---

## Project Structure

```
content-engine-v1/
├── src/
│   ├── cli.py                 # CLI inspector (inspect, history, export, outbox, stats, purge-dry-runs)
│   ├── graph/workflow.py      # LangGraph compiled workflow + CLI entrypoint
│   ├── nodes/                 # Workflow nodes (researcher, supervisor, creator, critic, publisher, verifier)
│   ├── publishers/            # LinkedIn & X publisher adapters (live + local_queue)
│   ├── research/              # Multi-source ingestion (HN, Reddit, ArXiv, Blogs, Agent Reach)
│   ├── schemas/models.py      # Pydantic v2 models (TrendBrief, ContentPlan, DraftAsset, etc.)
│   ├── storage/db.py          # SQLite persistence + deduplication
│   └── utils/                 # LLM client, anti-slop linter, metrics
├── scripts/
│   └── run_daily.ps1          # Windows daily run wrapper + logging
├── skills/
│   └── content-engine-operator/
│       └── SKILL.md           # Hermes agent skill definition
├── tests/                     # 134+ pytest tests (offline, zero network)
├── data/content_engine.db     # SQLite ledger (gitignored)
├── outbox/                    # Queued publish receipts (gitignored)
├── logs/                      # Daily run logs (gitignored)
├── drafts/                    # Exported Markdown drafts (gitignored)
├── PLAN.md                    # 7-day execution plan with verification gates
└── pyproject.toml             # uv project config
```

---

## Verification Gates (All Must Pass)

```bash
# Lint
uv run ruff check .

# Tests (134+ tests, zero network calls)
uv run pytest

# End-to-end dry-run
uv run python -m src.graph.workflow --dry-run
```

---

## Development Notes

- **Python 3.12+**, managed by `uv`
- **Pydantic v2** for all schemas (strict, frozen, extra='forbid')
- **LangGraph** for workflow orchestration
- **LiteLLM** proxy for multi-provider LLM access (Gemini, Groq, NVIDIA, OpenRouter)
- **Zero live network in tests** — all adapters mocked via `conftest.py` fixtures
- **Anti-slop rules** enforced deterministically in `src/utils/anti_slop.py` (7 rule sets)

---

## License

MIT — Build your own content engine.