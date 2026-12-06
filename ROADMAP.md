# Content Engine V1 — Roadmap

## V1.0 (Shipped)
- Keyless research adapters: Hacker News (Algolia), ArXiv (Atom), Hugging Face Papers, Reddit (RSS), Blogs (RSS), Agent Reach CLI
- LangGraph orchestration with deterministic node routing and conditional retry edges
- Deterministic anti-slop & factuality gates (7 rule sets) before LLM critique
- Modular LinkedIn / X publishers with `local_queue` (default) and `live` modes
- SQLite persistence for trend briefs, content plans, drafts, critiques, receipts, verifications
- CLI: `inspect`, `outbox`, `stats`, `purge-dry-runs`, `history`, `export`
- 7-day topic deduplication across `content_plans` → `trend_briefs`
- Daily PowerShell ops wrapper (`scripts/run_daily.ps1`) with LiteLLM health check and timestamped logs
- Hermes Agent skill (`skills/content-engine-operator/SKILL.md`)

## V1.1 (Planned)
- Orphaned receipt cleanup in `purge-dry-runs`
- Docker Compose setup for LiteLLM proxy + Content Engine
- `--export-markdown` outbox flag for human review
- Lightweight metrics dashboard (HTML/JSON export)

## V2.0 (Horizon)
- Visual asset generation: carousel slides via Playwright, optional HF image generation
- Multi-platform scheduling (Buffer, Postiz MCP, Later)
- Feedback loop: engagement metrics → topic re-weighting
- Plugin architecture for custom research sources and publisher targets