"""
Content Engine V1 — Creator Node

Generates platform-native drafts (LinkedIn post + X thread) from ContentPlan.
Incorporates critique feedback on retries (version increments).

Platform-specific prompts loaded from config/voice.md rules.
"""

from __future__ import annotations

from src.schemas.models import (
    ContentType,
    DraftAsset,
    EngineState,
    Platform,
)
from src.storage.db import insert_draft_asset
from src.utils.llm import get_llm_client

# ──────────────────────────────────────────────────────────────────────────────
# SYSTEM PROMPTS (per platform, aligned with config/voice.md)
# ──────────────────────────────────────────────────────────────────────────────

CREATOR_SYSTEM_PROMPT_BASE = """You are the Content Engine V1 Creator — a senior AI/ML engineer writing for peers.

CORE VOICE (from config/voice.md):
- Direct, concrete, architecture-first. No marketing fluff, no hype.
- Show, don't tell. Lead with code patterns, benchmarks, trade-offs.
- "Here's what broke and how we fixed it" > "This is amazing."

FORBIDDEN (auto-fail):
- Cliché AI buzzwords: "in today's fast-paced", "delve into", "game-changer", "let's dive in",
  "unlock the power", "tapestry", "revolutionize", "here's why it matters", "buckle up", "unleash"
- Generic intros: "This article explores...", "In this post we'll...", "Let's take a deep dive...",
  "Master the art of...", "Ultimate guide to...", "Comprehensive guide...", "Everything you need to know..."
- Hyperbole: "amazing", "incredible", "mind-blowing", "must-see", "you won't believe", "secret"
- Broetry cadence: >60% lines = single short sentences (<60 chars) separated by blank lines

REQUIRED ANCHORS (every post must have at least ONE):
- Specific number/metric (e.g., "1000+ tokens/sec", "550B params", "sub-quadratic")
- Tool/library name (e.g., "LangGraph", "PyTorch", "AutoGen", "Groq", "vLLM", "Llama.cpp")
- URL to source (paper, repo, benchmark, blog)

STRICT FACTUALITY / ZERO HALLUCINATION (critical):
- Do NOT invent GitHub URLs, arXiv IDs, employee counts, latency benchmarks, or dollar figures
  that are not explicitly present in the TrendBrief.
- Only reference URLs and numbers from the TrendBrief (or clearly frame architectural patterns
  without fabricated metrics).
- If the TrendBrief says "the team built X", do not say "a team of 50 engineers built X".
- If no benchmark number is in the TrendBrief, do not invent one (e.g., "sub-10ms latency").

RETRY REWRITE RULE (critical):
When critique_feedback is provided, DO NOT paraphrase the rejected draft.
Rewrite from the raw TrendBrief facts to fix the listed violations.
Treat the rejected draft as if it never existed.
"""

CREATOR_SYSTEM_PROMPT_LINKEDIN = (
    CREATOR_SYSTEM_PROMPT_BASE
    + """

LINKEDIN PLATFORM RULES:
- Length: 150–3000 chars (target 1000–2500)
- Structure: 3–5 short paragraphs, line breaks for readability
- Hook: Lead with the concrete insight or trade-off in line 1
- Hashtags: MAX 3 (prefer 2–3). Hard limit: 3 hashtags per post.
- Emojis: MAX 2 (prefer 0–1). Use sparingly for visual anchor, not decoration.
- CTA: Optional — "What's your experience with X?" or "Code: [link]"

HARD FORMATTING CONSTRAINTS (enforced by deterministic linter):
- Hashtag count ≤ 3
- Emoji count ≤ 2
- Character count ≤ 3000
- Must have ≥1 concrete anchor (number, tool name, or URL from TrendBrief)
"""
)

CREATOR_SYSTEM_PROMPT_X = (
    CREATOR_SYSTEM_PROMPT_BASE
    + """

X / TWITTER PLATFORM RULES:
- Format: Numbered thread (1/5, 2/5...)
- Each tweet: ≤280 chars (hard limit)
- Tweet 1 (Hook): One-sentence summary + thread indicator (1/N)
- Tweets 2–N: One concrete point per tweet (architecture, benchmark, code snippet, trade-off)
- No fluff tweets — every tweet must carry signal
- Hashtags: MAX 2 total across entire thread
- Emojis: MAX 1 total across entire thread
- No "Read more" links — thread is self-contained

HARD FORMATTING CONSTRAINTS (enforced by deterministic linter):
- Hashtag count ≤ 2 (across entire thread)
- Emoji count ≤ 1 (across entire thread)
- Each tweet ≤ 280 chars
- Must have ≥1 concrete anchor (number, tool name, or URL from TrendBrief)
"""
)


# ──────────────────────────────────────────────────────────────────────────────
# USER TEMPLATES (per platform)
# ──────────────────────────────────────────────────────────────────────────────

CREATOR_USER_TEMPLATE_LINKEDIN = """ContentPlan:
- Trend: {trend_title}
- Angle: {angle}
- Key Points: {key_points}
- Visual Prompt: {visual_prompt}

{feedback_section}

Generate a SINGLE LinkedIn post. Return ONLY valid JSON:
{{
  "drafts": [
    {{
      "platform": "linkedin",
      "content_type": "linkedin_post",
      "text": "...",
      "media_paths": [],
      "character_count": 1234
    }}
  ]
}}"""

CREATOR_USER_TEMPLATE_X = """ContentPlan:
- Trend: {trend_title}
- Angle: {angle}
- Key Points: {key_points}
- Visual Prompt: {visual_prompt}

{feedback_section}

Generate a SINGLE X/Twitter thread. Return ONLY valid JSON:
{{
  "drafts": [
    {{
      "platform": "x",
      "content_type": "x_thread",
      "text": "...",
      "media_paths": [],
      "character_count": 567
    }}
  ]
}}"""

# ──────────────────────────────────────────────────────────────────────────────
# RETRY CHECKLIST BUILDER
# ──────────────────────────────────────────────────────────────────────────────


def _build_retry_checklist(feedback: str) -> str:
    """
    Build a mandatory checklist from critique feedback for retry rewrites.

    Extracts specific anti-slop violations and formats them as a numbered
    checklist that the Creator MUST fix in the rewrite.
    """
    if not feedback:
        return ""

    checklist_items = []

    # Parse common anti-slop violations from feedback
    feedback_lower = feedback.lower()

    if "cliché" in feedback_lower or "buzzword" in feedback_lower:
        checklist_items.append(
            "✅ Remove ALL cliché AI buzzwords (no 'game-changer', 'delve into', 'unlock', 'tapestry', 'revolutionize', 'buckle up', 'unleash', 'in today\\'s fast-paced', 'let\\'s dive in', 'here\\'s why it matters')"
        )

    if "contrast trope" in feedback_lower:
        checklist_items.append(
            "✅ Remove formulaic contrast tropes ('it\\'s not just X, it\\'s Y' / 'not just X, but Y')"
        )

    if "emoji" in feedback_lower:
        checklist_items.append("✅ Fix emoji count: LinkedIn ≤2, X ≤1 (prefer 0–1)")

    if "hashtag" in feedback_lower or "hashtag stuffing" in feedback_lower:
        checklist_items.append(
            "✅ Fix hashtag count: LinkedIn ≤3 (prefer 2–3), X ≤2 (across entire thread)"
        )

    if "broetry" in feedback_lower:
        checklist_items.append(
            "✅ Fix broetry cadence: ≤60% of lines as single short sentences <60 chars"
        )

    if "concrete anchor" in feedback_lower or "missing concrete" in feedback_lower:
        checklist_items.append(
            "✅ Add ≥1 concrete anchor from TrendBrief: specific number/metric, tool/library name, or URL"
        )

    if (
        "char limit" in feedback_lower
        or "exceeds" in feedback_lower
        or "character" in feedback_lower
    ):
        checklist_items.append(
            "✅ Fix character limits: LinkedIn ≤3000, X ≤280 per tweet"
        )

    if (
        "hallucinat" in feedback_lower
        or "fabricat" in feedback_lower
        or "invent" in feedback_lower
    ):
        checklist_items.append(
            "✅ ZERO HALLUCINATION: Remove any GitHub URLs, arXiv IDs, employee counts, latency benchmarks, or dollar figures NOT in TrendBrief"
        )

    if "grounding" in feedback_lower and "low" in feedback_lower:
        checklist_items.append(
            "✅ Improve grounding: Reference more key points from TrendBrief (≥50% coverage)"
        )

    if "fluff" in feedback_lower and "fluff" not in " ".join(checklist_items).lower():
        checklist_items.append(
            "✅ Remove marketing fluff: no hyperbole, no generic intros, senior engineer tone"
        )

    if "tone" in feedback_lower:
        checklist_items.append(
            "✅ Fix tone: Direct, concrete, architecture-first. Show trade-offs, not hype."
        )

    if not checklist_items:
        # Generic fallback
        checklist_items.append("✅ Fix all issues listed in critique feedback above")

    if checklist_items:
        return (
            "\n\nMANDATORY RETRY CHECKLIST (fix ALL before resubmit):\n"
            + "\n".join(f"  {item}" for item in checklist_items)
            + "\n\nRewrite from TrendBrief facts ONLY. Do not paraphrase the rejected draft."
        )

    return ""


# ──────────────────────────────────────────────────────────────────────────────
# NODE
# ──────────────────────────────────────────────────────────────────────────────


async def creator_node(state: EngineState) -> EngineState:
    """
    Creator node: generate DraftAssets for each target platform.
    Uses platform-specific prompts and critique feedback on retries.
    """
    if not state.content_plan:
        state.errors.append("No content plan available")
        state.current_node = "ERROR"
        return state

    plan = state.content_plan
    retry_count = state.retry_count
    feedback = state.current_draft.critique_feedback if state.current_draft else None

    feedback_section = ""
    if feedback and retry_count > 0:
        checklist = _build_retry_checklist(feedback)
        feedback_section = (
            f"CRITIQUE FEEDBACK (retry {retry_count}/2):\n{feedback}\n\n"
            "RETRY REWRITE RULE: Do NOT paraphrase the rejected draft. "
            "Rewrite from the raw TrendBrief facts above to fix the listed violations. "
            "Treat the rejected draft as if it never existed."
            f"{checklist}"
        )

    # Detect dry-run mode from state (consistent with researcher_node)
    dry_run = state.errors is not None and any(
        "DRY_RUN" in str(e) for e in state.errors
    )
    client = get_llm_client(dry_run=dry_run)

    # Generate draft for each target platform using platform-specific prompts
    draft_assets = []
    for platform in plan.target_platforms:
        if platform == Platform.LINKEDIN:
            system_prompt = CREATOR_SYSTEM_PROMPT_LINKEDIN
            user_template = CREATOR_USER_TEMPLATE_LINKEDIN
        elif platform == Platform.X:
            system_prompt = CREATOR_SYSTEM_PROMPT_X
            user_template = CREATOR_USER_TEMPLATE_X
        else:
            # Fallback for future platforms
            system_prompt = CREATOR_SYSTEM_PROMPT_BASE
            user_template = CREATOR_USER_TEMPLATE_LINKEDIN

        messages = [
            {"role": "system", "content": system_prompt},
            {
                "role": "user",
                "content": user_template.format(
                    trend_title=plan.trend_brief.title,
                    angle=plan.angle,
                    key_points="\n".join(f"- {kp}" for kp in plan.key_points),
                    visual_prompt=plan.visual_prompt or "None",
                    feedback_section=feedback_section,
                ),
            },
        ]

        try:
            response = await client.acall_reason(
                messages=messages,
                response_model=None,  # We parse manually for flexibility
                max_tokens=4096,
                temperature=0.4,
            )
        except BaseException as e:  # noqa: BLE001
            state.errors.append(f"Creator LLM call failed for {platform.value}: {e}")
            state.current_node = "ERROR"
            return state

        # Parse response
        import json

        try:
            parsed = json.loads(response) if isinstance(response, str) else response
            drafts_data = parsed.get("drafts", [])
        except (json.JSONDecodeError, AttributeError) as e:
            state.errors.append(
                f"Failed to parse creator response for {platform.value}: {e}"
            )
            state.current_node = "ERROR"
            return state

        if not drafts_data:
            state.errors.append(f"No draft generated for {platform.value}")
            state.current_node = "ERROR"
            return state

        draft_data = drafts_data[0]
        draft = DraftAsset(
            content_plan_id=plan.trend_brief.content_hash,
            platform=platform,
            content_type=ContentType(draft_data["content_type"]),
            text=draft_data["text"],
            media_paths=draft_data.get("media_paths", []),
            character_count=draft_data["character_count"],
            version=retry_count + 1,
            critique_feedback=feedback if retry_count > 0 else None,
        )
        insert_draft_asset(draft)
        draft_assets.append(draft)

        # Set first draft as current_draft for critique
        if not state.current_draft:
            state.current_draft = draft

    state.draft_assets = draft_assets
    state.current_node = "critic"
    return state


# ──────────────────────────────────────────────────────────────────────────────
# CLI for standalone testing
# ──────────────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    import asyncio

    from src.nodes.researcher import researcher_node
    from src.nodes.supervisor import supervisor_node
    from src.storage.db import init_db

    async def main():
        init_db()
        state = EngineState(errors=["DRY_RUN"])
        state = await researcher_node(state)
        state = await supervisor_node(state)
        state = await creator_node(state)

        print(f"Generated {len(state.draft_assets)} drafts:")
        for draft in state.draft_assets:
            print(f"\n--- {draft.platform.value} (v{draft.version}) ---")
            print(f"Chars: {draft.character_count}")
            print(f"Text:\n{draft.text[:200]}...")

    asyncio.run(main())
