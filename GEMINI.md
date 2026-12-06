# Content Engine V1 — Engineering Guardrails

## 1. Python Isolation (`uv` ONLY)
- **NEVER** run global `pip install` or modify system Python 3.11.
- System Python 3.11 hosts `litellm` (v1.112.1) and `hermes-agent` (v0.19.0) — these must remain untouched.
- All Content Engine V1 packages (LangGraph, Pydantic v2, Crawl4AI, FFmpeg wrappers, etc.) install **strictly inside** the project's `uv` virtual environment at `C:\Users\HP\content-engine-v1\.venv`.
- Commands: `uv init`, `uv venv --python 3.11`, `uv add <pkg>`, `uv run <cmd>`.

## 2. Local LiteLLM Proxy Routing
- All LLM calls route through **local LiteLLM proxy** at `http://127.0.0.1:4000/v1`.
- Authentication: `Authorization: Bearer $env:LITELLM_MASTER_KEY` (read from Windows User environment variables).
- Model aliases (configured in `litellm-config.yaml`):
  | Alias | Underlying Model | Role |
  |-------|------------------|------|
  | `reason` | NVIDIA NIM `nemotron-3-ultra-550b-a55b` | Supervisor, Planner, Critic, OpenCode plan/build/reviewer |
  | `fast` | Groq `openai/gpt-oss-120b` | Research triage, formatting, JSON extraction, Hermes compression, OpenCode explore |
  | `long-context` | Google AI Studio `gemini-3.8-flash` | Synthesizer: long transcripts, threads, articles |
  | `code` | Google AI Studio `gemini-4-hydrogen` | Heavy architecture: complex multi-file refactors |
  | `overflow` | OpenRouter free + Nemotron/Gemma fallbacks | Last-resort fallback (50 req/day cap) |
- **ZERO hardcoded API keys** anywhere in code or config. All keys via `os.environ/...` in LiteLLM config.

## 3. Reasoning-Model Token Guardrail
- When calling `litellm/reason` (Nemotron), **always pass `max_tokens >= 512`**.
- Small token caps (e.g., `max_tokens=20`) get consumed by internal reasoning traces, returning empty `message.content` even on HTTP 200.

## 4. Code Quality & Determinism
- **Pydantic v2** for all schemas (strict validation, `model_config = ConfigDict(extra='forbid')`).
- **LangGraph `StateGraph`** for orchestration — typed state, conditional edges, retry loops.
- **Ruff** for linting (`uv run ruff check .` must exit 0).
- **Pytest** with fixed random seeds (`pytest -p no:randomly` or `randomly` plugin with fixed seed).
- **Zero external network calls during unit tests** — use mocks/fixtures for LiteLLM, HTTP, DB.
- **Structured logging** (JSON) for all nodes; SQLite for persistence.

## 5. Testing Standards
- Unit tests: Pydantic validation, SQLite deduplication, critique retry routing, graph `--dry-run`.
- Integration tests (Day 2+): Live research ingestion, real publishing, verification.
- Test fixtures in `tests/fixtures/` — no live API calls in CI.

## 6. Environment Variables
- `.env.example` documents required vars; actual `.env` is gitignored.
- Required for runtime:
  - `LITELLM_BASE_URL` (default `http://127.0.0.1:4000/v1`)
  - `LITELLM_MASTER_KEY` (from Windows User env)
  - `GEMINI_API_KEY`, `GROQ_API_KEY`, `NVIDIA_API_KEY`, `OPENROUTER_API_KEY` (for LiteLLM proxy, not direct use)

## 7. Git Hygiene
- `.gitignore` excludes: `.venv/`, `data/*.db`, `__pycache__/`, `.env`, `*.pyc`, `.pytest_cache/`, `.ruff_cache/`, `artifacts/`.

## 8. PowerShell JSON Escaping
- Never use `curl.exe` with backslash-escaped quotes in PowerShell.
- Use `Invoke-RestMethod` with `ConvertTo-Json` for manual LiteLLM endpoint testing.

---

**Reference**: `content_engine_v1_blueprint.pdf` (single source of truth for Days 1–7).