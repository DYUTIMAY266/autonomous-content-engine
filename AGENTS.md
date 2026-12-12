# Content Engine V1 — Agent Instructions (AGENTS.md)

This document defines the exact local commands, architecture boundaries, Pydantic v2 rules, and zero-secret policy for agents working on this repository.

---

## 1. Exact Local Commands

### Environment Setup
```bash
# Install uv (if not present)
curl -LsSf https://astral.sh/uv/install.sh | sh  # macOS/Linux
# or: powershell -c "irm https://astral.sh/uv/install.ps1 | iex"  # Windows

# Sync dependencies (locked, reproducible)
uv sync --frozen

# Verify environment
uv run python -c "import pydantic; print(pydantic.VERSION)"  # Must be 2.x
```

### Development Commands
```bash
# Lint (Ruff - fast, comprehensive)
uv run ruff check .
uv run ruff format --check .

# Type check (optional, if mypy configured)
# uv run mypy src

# Tests (155 offline unit tests, zero network calls)
uv run pytest -v --tb=short

# Security scans
uv run bandit -r src -ll
uv run pip-audit -r requirements.txt

# End-to-end dry-run (mock LLMs, no API keys needed)
uv run python -m src.graph.workflow --dry-run

# CLI inspection commands
uv run python -m src.cli stats
uv run python -m src.cli history --limit 5
uv run python -m src.cli inspect --run-id <run_id>
uv run python -m src.cli export --run-id <run_id> --out drafts/
uv run python -m src.cli outbox --limit 10
uv run python -m src.cli purge-dry-runs
```

### Promptfoo Evaluations
```bash
# Install promptfoo (Node.js required)
npm install -g promptfoo@latest

# Validate config
promptfoo validate config -c evals/promptfooconfig.yaml

# Run evaluations (uses mock mode via LLM_API_KEY=sk-test-mock-0000)
promptfoo eval -c evals/promptfooconfig.yaml --max-concurrency 2

# View results
promptfoo view -c evals/promptfooconfig.yaml
```

### Build & Package
```bash
# Build wheel/sdist
uv build

# Verify package
uv run pip install dist/*.whl
```

---

## 2. Architecture Boundaries

```
content-engine-v1/
├── src/
│   ├── cli.py                    # CLI inspector (read-only DB queries)
│   ├── graph/
│   │   └── workflow.py           # LangGraph compiled StateGraph + CLI entrypoint
│   ├── nodes/                    # Workflow nodes (pure async functions)
│   │   ├── researcher.py         # Multi-source ingestion → TrendBriefs
│   │   ├── supervisor.py         # Dedup + scoring → ContentPlan
│   │   ├── creator.py            # ContentPlan → DraftAssets (per platform)
│   │   ├── critic.py             # Deterministic + LLM audit → CritiqueResult
│   │   ├── publisher.py          # DraftAssets → PublishReceipts (queue/live)
│   │   └── verifier.py           # HTTP + DOM check → VerificationReports
│   ├── publishers/               # Platform adapters (LinkedIn, X)
│   │   ├── base.py               # Abstract base + local_queue implementation
│   │   ├── linkedin.py           # LinkedIn API adapter
│   │   └── x.py                  # X/Twitter API adapter
│   ├── research/                 # Source adapters (keyless, mocked in tests)
│   │   ├── arxiv.py              # ArXiv RSS/API
│   │   ├── blogs_rss.py          # Generic RSS feed parser
│   │   ├── crawler.py            # Generic HTTP + BeautifulSoup
│   │   ├── hf_papers.py          # Hugging Face Papers
│   │   ├── hn.py                 # Hacker News Algolia API
│   │   ├── reddit.py             # Reddit JSON endpoints
│   │   └── agent_reach.py        # Agent Reach integration (optional)
│   ├── schemas/
│   │   └── models.py             # Pydantic v2 models (frozen, extra=forbid)
│   ├── storage/
│   │   └── db.py                 # SQLite persistence + deduplication
│   ├── utils/
│   │   ├── llm.py                # LLM client + guardrails integration
│   │   ├── anti_slop.py          # Deterministic quality linter
│   │   └── metrics.py            # CLI stats aggregation
│   └── core/
│       └── llm_guardrails.py     # Pydantic v2 validation, retries, redaction
├── tests/                        # 155 pytest tests (conftest.py mocks all externals)
├── evals/                        # Promptfoo golden evaluations
│   ├── promptfooconfig.yaml      # Providers, prompts, assertions
│   ├── golden_dataset.yaml       # 30 test cases
│   ├── prompts/                  # file:// Jinja2 templates
│   └── schemas/                  # JSON schemas for output validation
├── config/
│   └── voice.md                  # Voice & style specification
├── scripts/
│   └── run_daily.ps1             # Windows daily automation wrapper
├── .env.example                  # Documented env vars (synthetic placeholders only)
├── .gitignore                    # Ignores .env, data/, *.db, logs/, outbox/, caches
├── pyproject.toml                # uv project config (Python 3.11+, Pydantic 2, LangGraph)
├── uv.lock                       # Locked dependencies
└── README.md                     # This file
```

### Data Flow (LangGraph StateGraph)
```
RESEARCHER → SUPERVISOR → CREATOR → CRITIC → (retry loop max 2) → PUBLISHER → VERIFIER → END
                ↓                                                         ↑
            DEDUP CHECK                                              FAILED_CRITIQUE (END)
```

### Key Architectural Invariants
1. **No Phantom Publishes**: Failed critiques route to `FAILED_CRITIQUE` (END), never to Publisher
2. **Deterministic Gates First**: `anti_slop.py` runs before any LLM critique call
3. **SQLite Deduplication**: Content-hash + 7-day URL/title window at `content_plans` layer
4. **Dry-Run Default**: All nodes respect `state.errors` containing `"DRY_RUN"` for mock mode
5. **Zero Network in Tests**: All external adapters mocked via `tests/conftest.py` fixtures

---

## 3. Pydantic v2 Rules (Strict)

### Model Configuration (All Models)
```python
from pydantic import BaseModel, ConfigDict, Field

class MyModel(BaseModel):
    model_config = ConfigDict(
        extra="forbid",      # Reject unknown fields
        frozen=True,         # Immutable after creation
        validate_assignment=True,
        str_strip_whitespace=True,
    )
```

### Field Constraints (Required)
```python
# Strings with bounds
title: str = Field(..., min_length=1, max_length=500)
summary: str = Field(..., min_length=1, max_length=5000)

# URLs with pattern
source_url: str = Field(..., pattern=r"^https?://")

# Enums for closed sets
source_platform: Literal["reddit", "hackernews", "arxiv", "youtube", "x", "blog", "other"]

# Numeric bounds
novelty_score: float = Field(..., ge=0.0, le=1.0)
priority: int = Field(default=1, ge=1, le=10)

# Regex for hashes
content_hash: str = Field(..., pattern=r"^[a-f0-9]{64}$")

# Computed fields for derived validation
@computed_field
@property
def platform_limit_ok(self) -> bool:
    limits = {Platform.LINKEDIN: 3000, Platform.X: 280}
    return self.character_count <= limits.get(self.platform, 3000)
```

### Serialization
```python
# For DB storage (JSON-compatible)
model_dump(mode="json")

# For LangGraph checkpointing
def to_checkpoint(self) -> dict[str, Any]:
    return self.model_dump(mode="json")

@classmethod
def from_checkpoint(cls, data: dict[str, Any]) -> Self:
    return cls.model_validate(data)
```

### Validation Patterns
```python
# Factory methods for complex construction
@classmethod
def create(cls, ...) -> Self:
    # Compute derived fields (hashes, timestamps)
    return cls(...)

# Custom validators for cross-field logic
@field_validator("max_tokens")
@classmethod
def _validate_max_tokens(cls, v: int) -> int:
    if v < 512:
        raise ValueError("max_tokens must be >= 512 for reason model")
    return v
```

---

## 4. Zero-Secret Policy

### NEVER Commit
- `.env` files (real API keys, tokens, passwords)
- `data/*.db`, `*.sqlite*` (local databases with potential PII)
- `logs/`, `outbox/`, `drafts/` (operational artifacts)
- `.pytest_cache/`, `.promptfoo/`, `.ruff_cache/`, `.mypy_cache/`
- `uv.lock` (optional: keep for reproducible builds, but never secrets)

### Environment Variables (from `.env.example`)
```bash
# LLM Routing (required for --live)
LLM_BASE_URL=http://127.0.0.1:4000/v1
LLM_API_KEY=           # Set in OS User env vars, NOT in .env
FAST_MODEL=groq/llama-3.3-70b-versatile
REASON_MODEL=nvidia/nemotron-3-ultra-550b-a55b

# Guardrails
MAX_INPUT_CHARS=100000
MAX_OUTPUT_TOKENS=8192
LLM_MAX_RETRIES=2

# Database
DATABASE_PATH=data/content_engine.db
DEDUP_WINDOW_DAYS=7

# Logging
LOG_LEVEL=INFO
```

### Secret Handling in Code
```python
# ✅ CORRECT: Load from environment at runtime
from src.core.llm_guardrails import get_guardrail_config
config = get_guardrail_config()  # Reads LLM_API_KEY from os.environ

# ✅ CORRECT: Use synthetic placeholders in tests/CI
LLM_API_KEY=sk-test-mock-0000  # Only in CI/test, never production

# ❌ WRONG: Hardcode secrets
api_key = "sk-real-key-12345"

# ❌ WRONG: Log secrets
logger.info(f"Using API key: {api_key}")

# ✅ CORRECT: Redact in logs
from src.core.llm_guardrails import safe_log
logger.info(f"API call: {safe_log(response)}")
```

### CI/CD Secrets
- GitHub Actions: Use repository secrets for `LLM_API_KEY` (production only)
- CI runs use `sk-test-mock-0000` synthetic token
- Never expose real keys in logs, artifacts, or PR comments

---

## 5. Guardrails Integration (src/core/llm_guardrails.py)

### Configuration
```python
from src.core.llm_guardrails import get_guardrail_config, clamp_temperature, retry_with_backoff

config = get_guardrail_config()
# config.llm_base_url, config.fast_model, config.reason_model
# config.max_input_chars, config.max_output_tokens
# config.llm_max_retries, config.enable_pii_redaction
```

### Input Validation
```python
from src.core.llm_guardrails import validate_messages, ValidatedMessages

validated: ValidatedMessages = validate_messages(messages)
# Raises ValidationError if total chars > MAX_INPUT_CHARS
```

### Output Validation
```python
from src.core.llm_guardrails import validate_response, LLMResponse

validated: LLMResponse = validate_response(response_dict)
# Raises ValidationError if estimated tokens > MAX_OUTPUT_TOKENS
```

### Retry with Exponential Backoff
```python
from src.core.llm_guardrails import retry_with_backoff

@retry_with_backoff()  # Uses config.llm_max_retries, base_delay, max_delay
async def call_llm(...):
    ...
```

### Temperature Clamping
```python
from src.core.llm_guardrails import clamp_temperature

safe_temp = clamp_temperature(user_temp)  # Clamped to [min_temperature, max_temperature]
```

### Safe Logging (Auto-redacts PII/Secrets)
```python
from src.core.llm_guardrails import safe_log, redact_all

logger.info(f"Request: {safe_log(json.dumps(messages))}")
logger.info(f"Response: {safe_log(response_text)}")
```

---

## 6. Testing Standards

### Test Structure
```python
# tests/test_<module>.py
import pytest
from src.module import function_under_test

class TestFunctionName:
    def test_happy_path(self):
        result = function_under_test(valid_input)
        assert result.expected == "value"

    def test_edge_case(self):
        with pytest.raises(ValidationError):
            function_under_test(invalid_input)

    @pytest.mark.asyncio
    async def test_async_function(self):
        result = await async_function()
        assert result is not None
```

### Mocking External Dependencies
```python
# tests/conftest.py (already provides these fixtures)
@pytest.fixture
def mock_hn_client(monkeypatch):
    async def mock_fetch(*args, **kwargs):
        return [{"title": "Test", "url": "https://example.com", ...}]
    monkeypatch.setattr("src.research.hn.fetch_hn_stories", mock_fetch)
```

### Run Specific Tests
```bash
# Single test file
uv run pytest tests/test_guardrails.py -v

# Single test class
uv run pytest tests/test_guardrails.py::TestRedaction -v

# Single test
uv run pytest tests/test_guardrails.py::TestRedaction::test_redact_openai_key -v
```

---

## 7. Promptfoo Evaluation Standards

### Adding New Test Cases
1. Add Jinja2 template to `evals/prompts/<name>.j2`
2. Add test case to `evals/golden_dataset.yaml` with `vars` and `assert`
3. Use `type: custom` with inline Python for complex assertions
4. Run `promptfoo validate config -c evals/promptfooconfig.yaml` to verify

### Assertion Types
```yaml
# JSON schema validation
- type: json-schema
  schema: file://schemas/draft_output_schema.json

# Content checks
- type: contains
  value: "LangGraph"
- type: not-contains
  value: "game-changer"
- type: equals
  value: true
  path: "passed"

# Custom Python assertion (full power)
- type: custom
  command: |
    python3 -c "
import json, sys, re
data = json.load(sys.stdin)
# ... custom validation logic ...
print('OK')
"
```

---

## 8. Common Pitfalls to Avoid

| Pitfall | Correct Approach |
|---------|------------------|
| Hardcoding model names (`gpt-4o-mini`) | Use `config.fast_model` / `config.reason_model` from guardrails |
| Skipping input validation | Always `validate_messages(messages)` before LLM call |
| Logging raw responses | Use `safe_log(response)` or `redact_all(response)` |
| Unbounded retries | Use `@retry_with_backoff()` with `LLM_MAX_RETRIES` |
| Temperature > 1.0 | Use `clamp_temperature(temp)` |
| Mutable Pydantic models | Use `frozen=True` in `ConfigDict` |
| Extra fields allowed | Use `extra="forbid"` in `ConfigDict` |
| Real secrets in `.env` | Use OS User env vars; `.env` only for non-secret config |
| Network calls in tests | Mock all externals in `tests/conftest.py` |

---

## 9. Version Pinning (pyproject.toml)

```toml
[project]
requires-python = ">=3.11"
dependencies = [
    "pydantic>=2.14.4,<3",      # Pydantic v2 only
    "langgraph>=1.2.25,<2",     # LangGraph 1.x
    "openai>=3.65.0,<4",        # OpenAI SDK 3.x
    "pytest>=9.2.0,<10",        # Pytest 9.x
    "ruff>=0.17.6,<1",          # Ruff 0.x
]
```

---

## 10. Quick Reference: Agent Workflows

### Adding a New Research Source
1. Create `src/research/<source>.py` with async `fetch_<source>()` function
2. Add to `src/research/__init__.py`
3. Register in `src/nodes/researcher.py`
4. Add mock fixture in `tests/conftest.py`
5. Add test in `tests/test_research_adapters.py`

### Adding a New Publisher
1. Extend `src/publishers/base.py` abstract class
2. Implement `src/publishers/<platform>.py`
3. Register in `src/nodes/publisher.py`
4. Add test in `tests/test_publishers.py`

### Modifying Quality Gates
1. Update `src/utils/anti_slop.py` for deterministic rules
2. Update `src/nodes/critic.py` for LLM critique prompts
3. Add test cases in `evals/golden_dataset.yaml`
4. Run `promptfoo eval` to verify

### Updating Schema (Breaking Change)
1. Modify `src/schemas/models.py` with new fields/validators
2. Update `src/storage/db.py` SQL schema if persistent
3. Run migration or `init_db()` (dev only)
4. Update all dependent nodes
5. Run full test suite: `uv run pytest`

---

*This document is the single source of truth for agent operations on Content Engine V1.*
*Update it when architecture, commands, or policies change.*