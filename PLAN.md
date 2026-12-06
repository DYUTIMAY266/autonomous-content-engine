# Content Engine V1 — 7-Day Execution Plan & Verification Gates

Source: `content_engine_v1_blueprint.pdf` (single source of truth)

---

## Day 1 — Scaffold ✅ **COMPLETED**
**Objective**: Initialize project with uv, Pydantic v2 schemas, SQLite ledger, LLM client, and dry-run LangGraph workflow.

**Files Built**:
- [x] `GEMINI.md` — Engineering guardrails, uv-only rule, LiteLLM alias map, zero-leakage & testing standards
- [x] `PLAN.md` — This file (Day 1–7 milestone checklist with Day 1 checked off)
- [x] `.env.example` — Documented required environment variables
- [x] `.gitignore` — Ignoring `.venv/`, `data/*.db`, `__pycache__/`, `.env`, etc.
- [x] `src/schemas/models.py` — Pydantic v2 models: `TrendBrief`, `ContentPlan`, `DraftAsset`, `CritiqueResult`, `PublishReceipt`, `VerificationReport`, `EngineState`
- [x] `src/utils/llm.py` — Thin OpenAI-compatible client wrapper for `http://127.0.0.1:4000/v1` with `call_fast(...)`, `call_reason(...)`, structured Pydantic v2 JSON parsing, mock/dry-run mode
- [x] `src/storage/db.py` — SQLite persistence (`data/content_engine.db`) with tables for seen `content_hash` deduplication, drafts, publish receipts, verification reports
- [x] `src/nodes/researcher.py` — Stub/fixture ingestion ready for Day 2 `agent-reach` / `crawl4ai` / keyless APIs
- [x] `src/nodes/supervisor.py` — Deduplication against SQLite + topic selection into `ContentPlan`
- [x] `src/nodes/creator.py` — LinkedIn post + X thread `DraftAsset` generation, incorporating critique feedback on retries
- [x] `src/nodes/critic.py` — Platform length limits, anti-fluff checks, factual grounding → `CritiqueResult`
- [x] `src/nodes/publisher.py` — Clean adapter interface with Day 1 local dry-run mock
- [x] `src/nodes/verifier.py` — Deterministic URL/receipt verification interface logging `VerificationReport` to SQLite
- [x] `src/graph/workflow.py` — Compiled LangGraph `StateGraph`: `researcher → supervisor → creator → critic` (conditional retry loop back to `creator`, max 2 retries if `CritiqueResult.passed` is False) `→ publisher → verifier`. CLI entrypoint supporting `uv run python -m src.graph.workflow --dry-run`
- [x] `tests/` — Pytest unit tests covering Pydantic v2 validation, SQLite deduplication, critique retry routing, and end-to-end `--dry-run` graph execution

**Verification Gates (ALL MUST PASS)**:
- [x] `uv run ruff check .` exits 0
- [x] `uv run pytest` passes
- [x] `uv run python -m src.graph.workflow --dry-run` completes end-to-end

---

## Day 2 — Research ✅ **COMPLETED**
**Objective**: Wire live zero-cost ingestion in `src/nodes/researcher.py` (Reddit .json, HN Algolia, ArXiv Atom, Agent Reach CLI, Crawl4AI/BeautifulSoup) and make `--dry-run` return fixture trends without network calls.

**Files Added**:
- `src/research/__init__.py` — `ResearchOrchestrator`, unified `fetch_*` adapters
- `src/research/hn.py` — keyless Hacker News Algolia API queries → `TrendBrief`
- `src/research/reddit.py` — keyless Reddit JSON endpoints across LocalLLaMA, MachineLearning, LangChain
- `src/research/arxiv.py` — keyless ArXiv Atom API via feedparser
- `src/research/agent_reach.py` — bounded read-only `agent-reach` CLI subprocess (installed check + timeout)
- `src/research/crawler.py` — top-N article text enrichment (crawl4ai fallback → httpx+BS4)
- `src/nodes/researcher.py` — wired live mode (`--live`) and dry-run guardrails
- `tests/test_research_adapters.py` — comprehensive mocked unit tests (partial failure resilience, dedup, zero-network)

**Pass Gate**: `uv run python -m src.graph.workflow --dry-run` completes end-to-end (5 briefs, COMPLETED).

**Live Mode**: `uv run python -m src.graph.workflow --live` runs all four sources fault-tolerantly; remaining sources succeed even if 1–2 fail.

---

## Day 3 — Brain & Critic ✅ **COMPLETED**
**Objective**: Upgrade `supervisor.py`, `creator.py`, and `critic.py` with structured JSON outputs, voice calibration, anti-slop linter, and fix Day 2 live-run findings.

**Files Added / Modified**:
- `src/utils/anti_slop.py` — Deterministic anti-slop linter (`check_anti_slop(text, platform) -> list[str]`) covering 7 rule sets: cliché AI buzzwords, formulaic contrast tropes, excessive emojis, hashtag stuffing, broetry cadence, missing concrete anchors, platform character limits.
- `config/voice.md` — Voice & style specification for AI/ML engineering audience (LinkedIn & X rules, tone, formatting, anti-patterns).
- `src/nodes/critic.py` — Upgraded with deterministic anti-slop pre-check before LLM critic; immediate rejection if violations exist; skips pre-check in dry-run mode.
- `src/nodes/creator.py` — Upgraded with separate LinkedIn and X prompt templates aligned with `config/voice.md`; retry logic re-anchors to raw `TrendBrief` facts.
- `src/graph/workflow.py` — Updated conditional edge `should_retry_creator`: routes to `FAILED_CRITIQUE` (`END`) instead of `publisher` when retries are exhausted and critique failed (never publishes failed drafts).
- `src/research/hn.py` — Added AI/ML topic relevance filtering (`_is_ai_ml_story`) and expanded keyword search queries to drop off-topic/finance/billionaire stories.
- `src/nodes/researcher.py` — Added strict AI/ML keyword matching (`_is_ai_ml_related`) to filter ingested trends in both dry-run and live modes.
- `src/research/reddit.py` — Switched to keyless RSS feeds (`https://www.reddit.com/r/{sub}/hot/.rss`) parsed via `feedparser` to bypass 403 blocks.
- `tests/test_anti_slop.py` — 37 tests covering all 7 anti-slop rules, `FAILED_CRITIQUE` routing gate, and AI/ML topic filtering.
- `tests/test_critique_retry.py` — Updated to verify retry routing to `FAILED_CRITIQUE` when retries are exhausted without passing critique.
- `tests/test_research_adapters.py` — Updated Reddit tests for RSS/feedparser parsing.

**Verification Gates (ALL PASSED)**:
- [x] `uv run ruff check .` exits 0 (no errors)
- [x] `uv run pytest` passes (93 tests, 0 failures, 0 live network calls)
- [x] `uv run python -m src.graph.workflow --dry-run` completes end-to-end

---

## Day 4 — Visuals 🔄 **PENDING**
**Objective**: Build `src/media/carousel.py` (HTML-to-PNG/PDF slides) and optional Hugging Face image generator.

**Implementation**:
- Use Playwright (already installed with Crawl4AI) to render clean 1080×1350 LinkedIn carousel slides from structured bullet points
- Optionally add `HF_TOKEN` in LiteLLM for cover images

**Pass Gate**: Running the media builder outputs crisp PNG/PDF slides in `artifacts/` linked to the draft ID in SQLite.

---

## Day 5 — Publishers ✅ **COMPLETED**
**Objective**: Implement `src/nodes/publisher.py` for LinkedIn REST API auto-posting and X approval queue (or Postiz MCP).

**Implementation**:
- Created modular publisher adapters in `src/publishers/`:
  - `base.py`: Abstract `BasePublisher` interface + `PublishReceipt` model
  - `linkedin.py`: `LinkedInPublisher` with `mode="live"` (LinkedIn REST API `/rest/posts`) and `mode="local_queue"` (writes to `outbox/linkedin_<draft_id>.json`)
  - `x.py`: `XPublisher` with `mode="live"` (X API v2 `POST /2/tweets` with threading) and `mode="local_queue"` (writes to `outbox/x_<draft_id>.json`)
- Updated `src/nodes/publisher.py` to dispatch verified drafts through adapters, persist receipts to SQLite, run post-publish verification
- Dry-run mode completely side-effect-free (no network calls, no disk writes outside `tmp_path` in tests)
- Hardened Creator & Critic grounding + anti-slop compliance:
  - `creator.py`: Enforced HARD formatting constraints (LinkedIn max 3 hashtags, max 2 emojis; X max 2 hashtags, max 1 emoji); STRICT FACTUALITY / ZERO HALLUCINATION rules; retry prompt includes mandatory violation checklist
  - `critic.py`: Added `factuality` check to LLM rubric; penalizes fabricated URLs, repo names, numerical benchmarks, dollar figures, employee counts not in TrendBrief; deterministic `_check_factuality` function
- Added `outbox` CLI subcommand (`uv run python -m src.cli outbox`) to list queued/published receipts

**Pass Gate**: 
- `uv run ruff check .` exits 0
- `uv run pytest` passes (105+ tests)
- `uv run python -m src.graph.workflow --dry-run` completes end-to-end

---

## Day 6 — Observability, Ops & Skill ✅ **COMPLETED**
**Objective**: Run observability & metrics dashboard, topic cooldown & cross-run deduplication, Windows automation & ops runbook, Hermes agent skill definition.

**Files Added / Modified**:
- `src/utils/metrics.py` — Pipeline telemetry aggregation: total runs, pass rate (COMPLETED vs FAILED_CRITIQUE), average retry count, average critique sub-scores (grounding, fluff, length, tone, factuality), top source platforms, outbox queue/published counts
- `src/cli.py` — Added `stats` subcommand (terminal summary table) and `purge-dry-runs` subcommand (deletes legacy `--dry-run`/mock receipts: `Plan: b2a7f37a4dd4` or `DRY_RUN` errors)
- `src/storage/db.py` — Added `trend_brief_dedup_check(source_url, title)` with configurable `DEDUP_WINDOW_DAYS` (default 7)
- `src/nodes/supervisor.py` — Filters trends via 7-day URL/title deduplication before LLM evaluation
- `scripts/run_daily.ps1` — PowerShell wrapper: LiteLLM health check (`/health/liveliness` or `/v1/models`), runs `uv run python -m src.graph.workflow --live`, logs timestamped stdout/stderr to `logs/run_YYYY-MM-DD.log` (auto-created, gitignored), prints `stats`
- `README.md` — Architecture overview, `.env` keys, all CLI commands (`--dry-run`, `--live`, `inspect`, `history`, `export`, `outbox`, `stats`, `purge-dry-runs`), Windows Task Scheduler setup
- `skills/content-engine-operator/SKILL.md` — Hermes skill with 5 actions: `trigger_run`, `inspect_outbox`, `check_stats`, `purge_dry_runs`, `inspect_run`

**Verification Gates (ALL PASSED)**:
- [x] `uv run ruff check .` exits 0
- [x] `uv run pytest` passes (134+ tests, 0 failures, 0 live network calls)
- [x] `uv run python -m src.graph.workflow --dry-run` completes end-to-end

---

## Day 7 — Autonomy 🔄 **PENDING**
**Objective**: Schedule daily autonomous runs via Hermes cronjob and rotate exposed provider keys.

**Implementation**:
- Start `hermes gateway start`
- Register a daily morning cron job running Content Engine V1
- Rotate the 4 API keys (Gemini, Groq, NVIDIA, OpenRouter) in Windows User env vars

**Pass Gate**: Hermes executes a scheduled morning run unattended, generates a verified LinkedIn post + X draft, and logs the summary.

---

## Legend
- ✅ **COMPLETED** — All verification gates passed
- 🔄 **PENDING** — Not started
- 🚧 **IN PROGRESS** — Currently working
- ❌ **BLOCKED** — Waiting on dependency/decision