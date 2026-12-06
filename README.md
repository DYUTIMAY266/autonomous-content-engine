# Content Engine V1

[![CI](https://github.com/DYUTIMAY266/autonomous-content-engine/actions/workflows/ci.yml/badge.svg)](https://github.com/DYUTIMAY266/autonomous-content-engine/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](https://opensource.org/licenses/MIT)
[![Python 3.11+](https://img.shields.io/badge/Python-3.11+-blue.svg)](https://www.python.org/downloads/)

Autonomous research-to-draft pipeline for technical LinkedIn/X content. Researches AI/ML trends from keyless sources (Hacker News, ArXiv, Hugging Face Papers, RSS), writes grounded drafts, enforces deterministic anti-slop and factuality gates before any LLM critique, publishes via modular adapters (local queue or live API), and verifies receipts - 155 offline tests, SQLite 7-day deduplication, LangGraph orchestration.

---

## Visual Proof

### CLI Dry-Run + Test Suite
![CLI Dry-Run Preview](docs/assets/cli-run-preview.svg)

### Sample Output: LinkedIn Draft + Deterministic Critic Scores
![Sample Output Card](docs/assets/sample-output-card.svg)

---

## Architecture

```mermaid
flowchart LR
    subgraph Ingestion[Ingestion]
        HN[Hacker News]
        AX[ArXiv]
        HF[Hugging Face Papers]
        RSS[RSS / Blogs]
    end

    Ingestion --> Dedup[7-Day SQLite Dedup<br/>content_hash + URL/title window]

    Dedup --> Planner[LangGraph Planner<br/>TrendBrief -> ContentPlan]
    Planner --> Drafter[LangGraph Drafter<br/>LinkedIn / X Drafts]

    Drafter --> Critic[Deterministic Critic<br/>Anti-Slop + Factuality Gate]
    Critic -->|pass| Pub[Publisher<br/>local_queue / live API]
    Critic -->|fail x2| Fail[FAILED_CRITIQUE<br/>END]

    Pub --> Verify[Verifier<br/>HTTP + DOM Check]
    Verify --> DB[(SQLite Ledger<br/>runs, drafts, receipts)]

    Dedup --> DB
    Planner --> DB
    Drafter --> DB
    Critic --> DB
    Pub --> DB
```

**Key Properties:**
- **Deduplication**: Content-hash + 7-day URL/title window prevents repeats across daily runs
- **Quality Gate**: Critic enforces anti-slop rules, factual grounding, platform limits - max 2 retries
- **No Phantom Publishes**: Failed critiques route to `FAILED_CRITIQUE` (END), never to Publisher
- **Observability**: `uv run python -m src.cli stats` shows pass rates, retry counts, critique scores, source mix, outbox status
- **Dry-Run Default**: `uv run python -m src.graph.workflow --dry-run` runs fully offline with mocks

---

## Quickstart (3 Commands)

```bash
# 1. Install dependencies (uv-managed, Python 3.11+)
uv sync

# 2. Configure environment (optional for dry-run)
cp .env.example .env

# 3. Run end-to-end dry-run (zero API keys needed)
uv run python -m src.graph.workflow --dry-run
```

---

## CLI Reference

| Command | Description |
|---------|-------------|
| `uv run python -m src.graph.workflow --dry-run` | Full offline pipeline run (default) |
| `uv run python -m src.graph.workflow --live` | Live run (requires LiteLLM + API keys) |
| `uv run python -m src.cli inspect [--run-id ID]` | Show full run: trend, drafts, critiques, receipts |
| `uv run python -m src.cli history [--limit 10]` | List recent runs with status |
| `uv run python -m src.cli export [--run-id ID] [--out DIR]` | Export drafts to Markdown for review |
| `uv run python -m src.cli outbox [--limit 20]` | List queued/published receipts |
| `uv run python -m src.cli stats` | Pipeline dashboard: pass rate, retries, scores, sources, outbox |
| `uv run python -m src.cli purge-dry-runs` | Delete legacy `--dry-run`/mock receipts from SQLite |

### Example: `stats` Output

```
CONTENT ENGINE V1 - PIPELINE PERFORMANCE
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

## Engineering Trade-offs & Lessons Learned (V1)

### 1. Self-deduplication trap: Why 7-day deduplication joins `content_plans` against `trend_briefs`

Early versions deduplicated by querying `trend_briefs` alone for recent URLs/titles. This failed because a single trend brief can spawn multiple content plans (different angles, different platforms), and re-running the pipeline on the same brief would pass the brief-level check but produce duplicate plans. The fix: deduplicate at the `content_plans` layer by joining against `trend_briefs` - check whether *this specific brief* has already generated a plan in the last 7 days. This prevents re-processing the same source material while allowing fresh briefs on related topics.

### 2. SQLite concurrency under test/CLI load: Resolving `database is locked`

Parallel pytest workers and CLI invocations hitting the same SQLite file caused `OperationalError: database is locked`. Three fixes were necessary:
- `PRAGMA busy_timeout=30000` on every connection (waits up to 30s for lock release)
- Scoped `transaction()` context managers wrapping all multi-statement operations (reduces lock hold time)
- Isolated temp DB fixtures per test module via `tmp_path` (eliminates cross-test contention entirely)

### 3. Deterministic quality gates before LLM critique: Catching fluff, hashtag/emoji limits, and ungrounded claims before spending tokens

LLM critique is expensive and non-deterministic. V1 moves all checkable rules into a deterministic pre-pass (`src/utils/anti_slop.py`):
- Cliche AI buzzword detection (7 categories, regex-based)
- Formulaic contrast tropes ("Not X. But Y." patterns)
- Emoji/hashtag counting against platform limits (LinkedIn: <=3 hashtags, <=2 emojis; X: <=2 hashtags, <=1 emoji)
- Broetry cadence detection (single-sentence paragraphs)
- Missing concrete anchors (no code, no numbers, no proper nouns)
- Factual grounding: URLs, repo names, benchmarks, dollar figures, employee counts must appear in the source `TrendBrief`

Only drafts passing the deterministic gate reach the LLM critic, which then focuses solely on tone, structure, and nuanced factuality - cutting token spend by ~60% and eliminating hallucinated formatting violations.

---

## Testing & CI

- **155 offline unit tests** (zero live network calls) - all adapters mocked via `conftest.py` fixtures
- **Ruff linting** - `uv run ruff check .` enforces consistent style
- **GitHub Actions CI** - runs on every push/PR: `uv sync --frozen` -> `ruff check .` -> `pytest` -> dry-run workflow

```bash
# Lint
uv run ruff check .

# Tests (155 tests, zero network calls)
uv run pytest

# End-to-end dry-run
uv run python -m src.graph.workflow --dry-run
```

---

## Project Structure

```
content-engine-v1/
|--  .github/workflows/ci.yml      # GitHub Actions CI
|--  config/voice.md               # Voice & style specification
|--  docs/assets/                  # Visual assets for README
|   |--  cli-run-preview.svg
|   +--  sample-output-card.svg
|--  examples/                     # Sanitized sample outputs
|   |--  sample_linkedin_post.json
|   +--  sample_x_thread.json
|--  scripts/run_daily.ps1         # Windows daily run wrapper + logging
|--  skills/content-engine-operator/
|   +--  SKILL.md                  # Hermes agent skill definition
|--  src/
|   |--  cli.py                    # CLI inspector (inspect, history, export, outbox, stats, purge-dry-runs)
|   |--  graph/workflow.py         # LangGraph compiled workflow + CLI entrypoint
|   |--  nodes/                    # Workflow nodes (researcher, supervisor, creator, critic, publisher, verifier)
|   |--  publishers/               # LinkedIn & X publisher adapters (live + local_queue)
|   |--  research/                 # Multi-source ingestion (HN, Reddit, ArXiv, Blogs, HF Papers, Agent Reach)
|   |--  schemas/models.py         # Pydantic v2 models (TrendBrief, ContentPlan, DraftAsset, etc.)
|   |--  storage/db.py             # SQLite persistence + deduplication
|   +--  utils/                    # LLM client, anti-slop linter, metrics
|--  tests/                        # 155 pytest tests (offline, zero network)
|--  .env.example                  # Documented required environment variables
|--  .gitignore                    # Ignores .env, data/, *.db, logs/, outbox/, drafts/, GEMINI.md, caches
|--  .python-version               # Python 3.12
|--  pyproject.toml                # uv project config
|--  ROADMAP.md                    # Versioned roadmap (V1.0 shipped, V1.1 planned)
|--  uv.lock                       # Locked dependencies
+--  README.md                     # This file
```

---

## Configuration (`.env`)

Copy `.env.example` to `.env` and fill in values:

```bash
# LiteLLM Proxy (required for --live)
LITELLM_BASE_URL=http://127.0.0.1:4000/v1
# LITELLM_MASTER_KEY - set in Windows User env vars:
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
1. Open **Task Scheduler** -> **Create Basic Task**
2. Name: `Content Engine V1 Daily`
3. Trigger: **Daily** at your preferred time (e.g., 08:00 AM)
4. Action: **Start a Program**
   - Program: `powershell.exe`
   - Arguments: `-ExecutionPolicy Bypass -File "C:\path\to\content-engine-v1\scripts\run_daily.ps1"`
   - Start in: `C:\path\to\content-engine-v1`
5. Finish -> Right-click task -> **Properties** -> **Conditions** / **Settings**:
   - Uncheck "Start only if network available" (LiteLLM is local)
   - Check "Run only if network available" if using cloud LLMs
   - Check "Allow task to be run on demand"

### Option 2: Direct `uv` Command

If you prefer not to use the wrapper:

```powershell
# Program: C:\Users\<user>\.local\bin\uv.exe (or wherever uv is installed)
# Arguments: run python -m src.graph.workflow --live
# Start in: C:\path\to\content-engine-v1
```

> **Note**: Ensure `uv` is in system PATH or use full path. The wrapper script handles PATH resolution.

---

## Hermes Agent Skill

For AI-triggered runs via Hermes:

```
skills/content-engine-operator/SKILL.md
```

**Capabilities:**
- `trigger_run` - Execute daily pipeline (dry-run or live)
- `inspect_outbox` - List queued/published drafts
- `check_stats` - Show pipeline performance dashboard
- `purge_dry_runs` - Clean legacy mock data

Register with Hermes:
```bash
hermes skill install skills/content-engine-operator
```

---

## Development Notes

- **Python 3.11+**, managed by `uv`
- **Pydantic v2** for all schemas (strict, frozen, extra='forbid')
- **LangGraph** for workflow orchestration
- **LiteLLM** proxy for multi-provider LLM access (Gemini, Groq, NVIDIA, OpenRouter)
- **Zero live network in tests** - all adapters mocked via `conftest.py` fixtures
- **Anti-slop rules** enforced deterministically in `src/utils/anti_slop.py` (7 rule sets)

---

## License

MIT - Build your own content engine.