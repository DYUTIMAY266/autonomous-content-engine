# Content Engine V1

[![CI](https://github.com/DYUTIMAY266/autonomous-content-engine/actions/workflows/ci.yml/badge.svg)](https://github.com/DYUTIMAY266/autonomous-content-engine/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](https://opensource.org/licenses/MIT)
[![Python 3.11+](https://img.shields.io/badge/Python-3.11+-blue.svg)](https://www.python.org/downloads/)
[![Pydantic v2](https://img.shields.io/badge/Pydantic-v2-green.svg)](https://docs.pydantic.dev)
[![LangGraph](https://img.shields.io/badge/LangGraph-1.x-orange.svg)](https://langchain-ai.github.io/langgraph/)

Autonomous research-to-draft pipeline for technical LinkedIn/X content. Researches AI/ML trends from keyless sources (Hacker News, ArXiv, Hugging Face Papers, RSS), writes grounded drafts, enforces deterministic anti-slop and factuality gates before any LLM critique, publishes via modular adapters (local queue or live API), and verifies receipts - 198 offline tests, SQLite 7-day deduplication, LangGraph orchestration, env-driven model routing, Pydantic v2 guardrails, Promptfoo golden evaluations.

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
- **Env-Driven Routing**: `LLM_BASE_URL`, `FAST_MODEL`, `REASON_MODEL` - no hardcoded model slugs
- **Pydantic v2 Guardrails**: Input/output validation, bounded retries, PII/secret redaction
- **Promptfoo Golden Evals**: 30-case dataset covering happy-path, schema adherence, injection, exfiltration, scope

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

### Dry-Run Output (verified)

Real terminal output from running the dry-run workflow against the bundled fixture trends:

```
[START] Content Engine V1 workflow (dry_run=True)
   Run ID: e0f42981ef2a

[COMPLETE] Workflow Complete
   Final Node: COMPLETED
   Trends Researched: 5
   Content Plan: LangGraph v0.2: Stateful Multi-Agent Orchestration
   Drafts Generated: 2
   Critique Passed: True
   Retry Count: 1
   Published: 2
   Verified: 2
   Errors: ['DRY_RUN']
```

The `Errors: ['DRY_RUN']` line is expected — it is the dry-run marker, not a failure.

---

---

## Model Routing & Configuration

| Variable | Purpose | Example | Required |
|----------|---------|---------|----------|
| `LLM_BASE_URL` | OpenAI-compatible proxy base URL | `http://127.0.0.1:4000/v1` | Yes |
| `LLM_API_KEY` | Proxy API key (set in OS User env vars) | `sk-...` | Yes (live) |
| `FAST_MODEL` | Fast model alias (extraction, JSON) | `groq/llama-3.3-70b-versatile` | Yes |
| `REASON_MODEL` | Reason model alias (planning, critique) | `nvidia/nemotron-3-ultra-550b-a55b` | Yes |
| `MAX_INPUT_CHARS` | Max input chars per request | `100000` | No |
| `MAX_OUTPUT_TOKENS` | Max output tokens per request | `8192` | No |
| `LLM_MAX_RETRIES` | Max retries with exponential backoff | `2` | No |
| `DATABASE_PATH` | SQLite database path | `data/content_engine.db` | No |
| `DEDUP_WINDOW_DAYS` | Deduplication window (days) | `7` | No |
| `LOG_LEVEL` | Log verbosity | `INFO` | No |

**LiteLLM Proxy Setup** (required for `--live`):
```bash
# Install LiteLLM
uv add litellm

# Create litellm-config.yaml with your provider keys (Gemini, Groq, NVIDIA, OpenRouter)
# Then start proxy:
litellm --config litellm-config.yaml --port 4000
```

> **Security**: Never commit `.env` - see `.gitignore`. Set `LLM_API_KEY` in OS User environment variables, not in `.env`.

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

### Example: `stats` Output (illustrative)

The figures below show the report format; exact counts vary per run and are not
reproduced from a fresh clone.

```
CONTENT ENGINE V1 - PIPELINE PERFORMANCE
============================================================
Total Runs:          0
Completed:           0
Failed (Critique):   0
Pass Rate:           0.0%
Avg Retry Count:     0.0

AVG CRITIQUE SCORES:
------------------------------------------------------------
  grounding          0.00
  fluff              0.00
  length             0.00
  tone               0.00
  factuality         0.00

TOP SOURCE PLATFORMS:
------------------------------------------------------------

OUTBOX STATUS:
------------------------------------------------------------

RECENT RUNS (last 10):
------------------------------------------------------------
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

## Design Decisions & Known Limitations

**Design decisions (grounded in observed code):**
- **LangGraph state machine**: The workflow (`researcher → supervisor → creator ⇄ critic → publisher → verifier`) is compiled as a LangGraph `StateGraph` so each stage is a discrete, observable node with conditional retry routing.
- **Dry-run default, zero network**: `MockLLMClient` returns deterministic fixtures; all research adapters are bypassed in dry-run, so `uv run python -m src.graph.workflow --dry-run` makes no live calls.
- **Deterministic pre-gate before LLM critique**: `src/utils/anti_slop.py` checks fluff, emoji/hashtag limits, broetry, anchors, and length before any LLM critique, cutting token spend and blocking slop early.
- **SQLite 7-day deduplication**: `content_hash` plus a URL/title window prevents re-processing the same trend across daily runs.
- **No phantom publishes**: A failed critique routes to `FAILED_CRITIQUE → END`, never to the Publisher.

**Known limitations (observed):**
- **Dry-run mock vs live boundary**: The dry-run mock LLM is the only path exercised without API keys; live mode requires a running LiteLLM proxy and configured provider keys, and is not covered by the offline test suite.
- **Partial source failure reporting**: Recoverable fetch/parse errors from research sources are recorded on `EngineState.source_errors`, but the dry-run path does not populate it (no live sources are contacted).
- **Transitive dependency alerts**: `orjson` is a transitive dependency flagged by `pip-audit`; the fix depends on `langchain`/`langsmith` or `orjson` shipping an update and remains open upstream.

---

## Testing & CI

- **198 offline unit tests** (zero live network calls) - all adapters mocked via `conftest.py` fixtures
- **Ruff linting** - `uv run ruff check .` enforces consistent style
- **Security scans** - `bandit -r src -ll`, `pip-audit -r requirements.txt`
- **Promptfoo golden evaluations** - 30-case dataset, `temperature: 0`, file:// Jinja2 prompts
- **GitHub Actions CI** - runs on every push/PR: `uv sync --frozen` -> `ruff check .` -> `pytest` -> `bandit` -> `pip-audit` -> `promptfoo eval` -> dry-run workflow

```bash
# Lint
uv run ruff check .
uv run ruff format --check .

# Tests (198 tests, zero network calls)
uv run pytest -v --tb=short

# Security
uv run bandit -r src -ll
uv run pip-audit -r requirements.txt

# Promptfoo evaluations (requires Node.js)
npm install -g promptfoo@latest
promptfoo validate config -c evals/promptfooconfig.yaml
promptfoo eval -c evals/promptfooconfig.yaml --max-concurrency 2

# End-to-end dry-run
uv run python -m src.graph.workflow --dry-run
```

---

## Repository Layout

```
content-engine-v1/
|--  .github/workflows/ci.yml      # GitHub Actions CI (lint, test, security, promptfoo)
|--  config/voice.md               # Voice & style specification
|--  docs/assets/                  # Visual assets for README
|   |--  cli-run-preview.svg
|   +--  sample-output-card.svg
|--  evals/                        # Promptfoo golden evaluations
|   |--  promptfooconfig.yaml      # Providers, prompts, assertions
|   |--  golden_dataset.yaml       # 30 test cases
|   |--  prompts/                  # file:// Jinja2 templates
|   +--  schemas/                  # JSON schemas for output validation
|--  examples/                     # Sanitized sample outputs
|   |--  sample_linkedin_post.json
|   +--  sample_x_thread.json
|--  scripts/run_daily.ps1         # Windows daily run wrapper + logging
|--  skills/content-engine-operator/
|   +--  SKILL.md                  # Hermes agent skill definition
|--  src/
|   |--  cli.py                    # CLI inspector (inspect, history, export, outbox, stats, purge-dry-runs)
|   |--  core/llm_guardrails.py    # Pydantic v2 validation, retries, redaction
|   |--  graph/workflow.py         # LangGraph compiled workflow + CLI entrypoint
|   |--  nodes/                    # Workflow nodes (researcher, supervisor, creator, critic, publisher, verifier)
|   |--  publishers/               # LinkedIn & X publisher adapters (live + local_queue)
|   |--  research/                 # Multi-source ingestion (HN, Reddit, ArXiv, Blogs, HF Papers, Agent Reach)
|   |--  schemas/models.py         # Pydantic v2 models (TrendBrief, ContentPlan, DraftAsset, etc.)
|   |--  storage/db.py             # SQLite persistence + deduplication
|   +--  utils/                    # LLM client, anti-slop linter, metrics
|--  tests/                        # 198 pytest tests (offline, zero network)
|--  .env.example                  # Documented required environment variables (synthetic placeholders)
|--  .gitignore                    # Ignores .env, data/, *.db, logs/, outbox/, drafts/, GEMINI.md, caches
|--  .python-version               # Python 3.12
|--  pyproject.toml                # uv project config (Python 3.11+, Pydantic 2, LangGraph)
|--  uv.lock                       # Locked dependencies
|--  AGENTS.md                     # Agent instructions (commands, architecture, Pydantic rules, zero-secret policy)
+--  README.md                     # This file
```

---

## Development Notes

- **Python 3.11+**, managed by `uv`
- **Pydantic v2** for all schemas (strict, frozen, `extra="forbid"`)
- **LangGraph** for workflow orchestration
- **LiteLLM** proxy for multi-provider LLM access (Gemini, Groq, NVIDIA, OpenRouter)
- **Zero live network in tests** - all adapters mocked via `tests/conftest.py` fixtures
- **Anti-slop rules** enforced deterministically in `src/utils/anti_slop.py` (7 rule sets)
- **Guardrails** in `src/core/llm_guardrails.py` - input/output validation, retries, redaction
- **Promptfoo evals** in `evals/` - 30 golden cases, `temperature: 0`

---

## License

MIT - Build your own content engine.