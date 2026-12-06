"""
Content Engine V1 — Supervisor Node

Filters researched trends against SQLite deduplication, scores novelty/audience fit,
and produces a ContentPlan with editorial angle and target platforms.
"""

from __future__ import annotations

from src.schemas.models import ContentPlan, EngineState, Platform
from src.storage.db import trend_brief_dedup_check, upsert_content_plan
from src.utils.llm import get_llm_client

SUPERVISOR_SYSTEM_PROMPT = """You are the Content Engine V1 Supervisor — an expert technical content strategist.

Your job: Select the BEST trend from a list of researched topics and create an editorial plan.

Evaluation criteria:
1. NOVELTY: Is this genuinely new/insightful vs. rehashed? (0-1)
2. AUDIENCE FIT: Will our audience (AI engineers, ML practitioners, technical founders) care? (0-1)
3. ACTIONABILITY: Can we produce a concrete, grounded post with code/architecture insights? (0-1)
4. TIMELINESS: Is this trending NOW vs. old news? (0-1)

Output a JSON ContentPlan with:
- angle: Specific editorial hook (not generic "overview")
- target_platforms: ["linkedin", "x"] or subset
- key_points: 3-5 SPECIFIC, CONCRETE technical points to cover (MUST be non-empty array of strings, each 10-200 chars)
- visual_prompt: Description for media producer (or null)
- priority: 1-10 (higher = more important)

Be decisive. Pick ONE trend. If none meet the bar, return null.
CRITICAL: key_points MUST contain 3-5 items. Empty array will cause validation failure."""


SUPERVISOR_USER_TEMPLATE = """Trends to evaluate (deduplicated, newest first):

{trends_json}

Select the single best trend and create a ContentPlan. Return ONLY valid JSON matching the ContentPlan schema."""


async def supervisor_node(state: EngineState) -> EngineState:
    """
    Supervisor node: evaluate trends, pick the best one, create ContentPlan.
    Filters out trends already processed in the last DEDUP_WINDOW_DAYS (default 7).
    Deduplication only applies in live mode (not dry-run).
    """
    if not state.trend_briefs:
        state.errors.append("No trend briefs available from researcher")
        state.current_node = "ERROR"
        return state

    # In dry-run mode, skip deduplication to allow repeatable tests
    dry_run = "DRY_RUN" in (state.errors or [])
    if dry_run:
        filtered_briefs = state.trend_briefs
    else:
        # Filter out trends already processed in the dedup window (by URL or title)
        filtered_briefs = []
        for brief in state.trend_briefs:
            if trend_brief_dedup_check(brief.source_url, brief.title):
                # Skip this trend - already processed recently
                continue
            filtered_briefs.append(brief)

    if not filtered_briefs:
        state.errors.append("All trends filtered out by 7-day deduplication window")
        state.current_node = "ERROR"
        return state

    # Serialize trends for LLM prompt
    trends_data = []
    for brief in filtered_briefs:
        trends_data.append(
            {
                "title": brief.title,
                "summary": brief.summary,
                "source_url": brief.source_url,
                "source_platform": brief.source_platform,
                "novelty_score": brief.novelty_score,
                "audience_fit_score": brief.audience_fit_score,
                "engagement_signals": brief.engagement_signals,
                "content_hash": brief.content_hash,
            }
        )

    client = get_llm_client(dry_run=True)  # Day 1: always dry-run
    messages = [
        {"role": "system", "content": SUPERVISOR_SYSTEM_PROMPT},
        {
            "role": "user",
            "content": SUPERVISOR_USER_TEMPLATE.format(
                trends_json=__import__("json").dumps(trends_data, indent=2)
            ),
        },
    ]

    # Call reason model for planning (without response_model to get raw JSON)
    try:
        response_text = await client.acall_reason(
            messages=messages,
            response_model=None,
            max_tokens=2048,
            temperature=0.3,
        )
    except BaseException as e:  # noqa: BLE001
        state.errors.append(f"Supervisor LLM call failed: {e}")
        state.current_node = "ERROR"
        return state

    # Parse the JSON response
    import json

    try:
        plan_data = (
            json.loads(response_text)
            if isinstance(response_text, str)
            else response_text
        )
    except (json.JSONDecodeError, AttributeError) as e:
        state.errors.append(f"Supervisor response parsing failed: {e}")
        state.current_node = "ERROR"
        return state

    # Validate we got a plan
    if not plan_data:
        state.errors.append("Supervisor returned no plan (all trends below threshold)")
        state.current_node = "ERROR"
        return state

    # Select the first trend from filtered list as the chosen one (LLM should pick the best)
    selected_brief = filtered_briefs[0]

    # Fallback key_points if LLM returns empty or invalid list
    key_points = _filter_valid_key_points(plan_data.get("key_points", []))
    if len(key_points) < 2:
        # Generate fallback to ensure we have at least 2 concrete points
        fallback_points = _generate_fallback_key_points(selected_brief)
        # Merge: prefer LLM points, pad with fallback
        key_points = key_points + fallback_points
        key_points = key_points[:5]  # Cap at 5 per schema max_length

    # Construct ContentPlan with the selected trend_brief
    content_plan = ContentPlan(
        trend_brief=selected_brief,
        angle=plan_data.get("angle", "Technical deep dive"),
        target_platforms=[
            Platform(p) for p in plan_data.get("target_platforms", ["linkedin", "x"])
        ],
        key_points=key_points,
        visual_prompt=plan_data.get("visual_prompt"),
        priority=plan_data.get("priority", 5),
    )

    # Store in DB
    upsert_content_plan(content_plan)

    state.content_plan = content_plan
    state.selected_trend = content_plan.trend_brief
    state.current_node = "creator"
    return state


def _generate_fallback_key_points(brief) -> list[str]:
    """
    Generate 2-3 concrete key points from the trend brief's title and summary.
    Used as fallback when LLM returns empty/invalid key_points.
    """
    points = []
    summary = brief.summary or ""
    title = brief.title or ""

    # Extract technical keywords from title/summary
    import re

    # Priority-ordered patterns: specific frameworks/tools first, then concepts, then versions
    tech_patterns = [
        # Specific named frameworks/tools (highest priority)
        r"\b(?:LangGraph|AutoGen|CrewAI|Nemotron|Groq|LPU|NVIDIA|OpenAI|Anthropic|DeepMind|Hugging Face|LangChain|PyTorch|vLLM|Llama\.cpp|Ollama)\b",
        # Technical concepts
        r"\b(?:LLM|RAG|agent|inference|transformer|pytorch|GPU|multi-agent|state-space|reasoning|scaling laws|code synthesis|benchmark|architecture|orchestration)\b",
        # Version patterns (lowest priority - filter out if we have better terms)
        r"\b(?:v\d+\.\d+|version \d+\.\d+|release \d+\.\d+)\b",
    ]

    # Try to find specific technical mentions in priority order
    found_terms = []
    for pattern in tech_patterns:
        matches = re.findall(pattern, f"{title} {summary}", re.IGNORECASE)
        for m in matches:
            term = m.strip()
            if len(term) > 2 and term not in found_terms:
                found_terms.append(term)

    # Filter out version-only terms if we have substantive terms
    substantive_terms = [
        t for t in found_terms if not re.match(r"^v?\d+\.\d+$", t, re.IGNORECASE)
    ]
    terms_to_use = substantive_terms if substantive_terms else found_terms

    # Build concrete points from found terms
    if terms_to_use:
        terms_list = terms_to_use[:3]
        points.append(f"Technical architecture and design of {terms_list[0]}")
        if len(terms_list) > 1:
            points.append(
                f"Performance benchmarks and scaling characteristics of {terms_list[1]}"
            )
        if len(terms_list) > 2:
            points.append(
                f"Integration patterns and production deployment of {terms_list[2]}"
            )

    # Fallback generic points if no specific terms found
    if not points:
        points = [
            f"Core technical approach behind {title[:80]}",
            "Key performance metrics and benchmark results",
            "Production considerations and integration patterns",
        ]

    # Ensure 2-3 points
    return points[:3]


def _filter_valid_key_points(key_points: list) -> list[str]:
    """Filter key_points to keep only non-empty strings, return empty list if none valid."""
    if not isinstance(key_points, list):
        return []
    return [kp for kp in key_points if isinstance(kp, str) and kp.strip()]


# CLI for standalone testing
if __name__ == "__main__":
    import asyncio

    from src.storage.db import init_db

    async def main():
        init_db()
        from src.nodes.researcher import researcher_node

        state = EngineState(errors=["DRY_RUN"])
        state = await researcher_node(state)
        state = await supervisor_node(state)

        if state.content_plan:
            print(f"Selected: {state.content_plan.trend_brief.title}")
            print(f"Angle: {state.content_plan.angle}")
            print(
                f"Platforms: {[p.value for p in state.content_plan.target_platforms]}"
            )
            print(f"Key Points: {state.content_plan.key_points}")
            print(f"Priority: {state.content_plan.priority}")
        else:
            print("No plan generated")
            print(f"Errors: {state.errors}")

    asyncio.run(main())
