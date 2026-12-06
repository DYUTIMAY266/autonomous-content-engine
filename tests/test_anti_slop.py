"""
Content Engine V1 — Anti-Slop Linter Tests

Tests all deterministic anti-slop rules:
- Cliché AI buzzwords
- Formulaic contrast tropes
- Excessive emojis (platform-specific limits)
- Hashtag stuffing (platform-specific limits)
- Broetry cadence
- Missing concrete anchor
- Platform character limits
"""

import pytest

from src.utils.anti_slop import check_anti_slop


class TestAntiSlop:
    """Tests for check_anti_slop function."""

    # ── 1. Cliché AI buzzwords ────────────────────────────────────────────────

    def test_cliche_buzzword_in_today_fast_paced(self):
        text = "In today's fast-paced world of AI, we need better tools."
        violations = check_anti_slop(text, "linkedin")
        assert any("Cliché AI buzzword detected" in v for v in violations)

    def test_cliche_buzzword_delve_into(self):
        text = "Let's delve into the architecture of LLMs."
        violations = check_anti_slop(text, "linkedin")
        assert any("Cliché AI buzzword detected" in v for v in violations)

    def test_cliche_buzzword_game_changer(self):
        text = "This is a game-changer for the industry."
        violations = check_anti_slop(text, "x")
        assert any("Cliché AI buzzword detected" in v for v in violations)

    def test_cliche_buzzword_lets_dive_in(self):
        text = "Let's dive in and explore the code."
        violations = check_anti_slop(text, "linkedin")
        assert any("Cliché AI buzzword detected" in v for v in violations)

    def test_cliche_buzzword_unlock_power(self):
        text = "Unlock the power of transformers with this guide."
        violations = check_anti_slop(text, "x")
        assert any("Cliché AI buzzword detected" in v for v in violations)

    def test_cliche_buzzword_tapestry(self):
        text = "A tapestry of neural networks awaits."
        violations = check_anti_slop(text, "linkedin")
        assert any("Cliché AI buzzword detected" in v for v in violations)

    def test_cliche_buzzword_revolutionize(self):
        text = "This will revolutionize how we build agents."
        violations = check_anti_slop(text, "x")
        assert any("Cliché AI buzzword detected" in v for v in violations)

    def test_cliche_buzzword_heres_why_it_matters(self):
        text = "Here's why it matters for your workflow."
        violations = check_anti_slop(text, "linkedin")
        assert any("Cliché AI buzzword detected" in v for v in violations)

    def test_cliche_buzzword_buckle_up(self):
        text = "Buckle up, we're going deep."
        violations = check_anti_slop(text, "x")
        assert any("Cliché AI buzzword detected" in v for v in violations)

    def test_cliche_buzzword_unleash(self):
        text = "Unleash the potential of your models."
        violations = check_anti_slop(text, "linkedin")
        assert any("Cliché AI buzzword detected" in v for v in violations)

    def test_case_insensitive_buzzword_detection(self):
        text = "IN TODAY'S FAST-PACED world, GAME-CHANGER tools emerge."
        violations = check_anti_slop(text, "linkedin")
        assert len(violations) >= 2

    # ── 2. Formulaic contrast tropes ────────────────────────────────────────

    def test_contrast_trope_not_just_x_but_y(self):
        text = "It's not just a model, it's a platform."
        violations = check_anti_slop(text, "linkedin")
        assert any("Formulaic contrast trope" in v for v in violations)

    def test_contrast_trope_not_just_x_comma_it_is_y(self):
        text = "Not just a library, but a framework."
        violations = check_anti_slop(text, "x")
        assert any("Formulaic contrast trope" in v for v in violations)

    # ── 3. Excessive emojis ───────────────────────────────────────────────────

    def test_linkedin_emoji_limit_2(self):
        text = "Great post! 🚀 🎉 🔥"
        violations = check_anti_slop(text, "linkedin")
        assert any("Too many emojis on LinkedIn" in v for v in violations)

    def test_linkedin_emoji_ok_at_2(self):
        text = "Great post! 🚀 🎉"
        violations = check_anti_slop(text, "linkedin")
        assert not any("Too many emojis" in v for v in violations)

    def test_x_emoji_limit_1(self):
        text = "Great post! 🚀 🎉"
        violations = check_anti_slop(text, "x")
        assert any("Too many emojis on X" in v for v in violations)

    def test_x_emoji_ok_at_1(self):
        text = "Great post! 🚀"
        violations = check_anti_slop(text, "x")
        assert not any("Too many emojis" in v for v in violations)

    # ── 4. Hashtag stuffing ───────────────────────────────────────────────────

    def test_linkedin_hashtag_limit_3(self):
        text = "AI #LLM #ML #LangGraph #AutoGen #CrewAI"
        violations = check_anti_slop(text, "linkedin")
        assert any("Hashtag stuffing on LinkedIn" in v for v in violations)

    def test_linkedin_hashtag_ok_at_3(self):
        text = "AI #LLM #ML #LangGraph"
        violations = check_anti_slop(text, "linkedin")
        assert not any("Hashtag stuffing" in v for v in violations)

    def test_x_hashtag_limit_2(self):
        text = "AI #LLM #ML #LangGraph"
        violations = check_anti_slop(text, "x")
        assert any("Hashtag stuffing on X" in v for v in violations)

    def test_x_hashtag_ok_at_2(self):
        text = "AI #LLM #ML"
        violations = check_anti_slop(text, "x")
        assert not any("Hashtag stuffing" in v for v in violations)

    # ── 5. Broetry cadence ────────────────────────────────────────────────────

    def test_broetry_detected(self):
        # >60% of lines are single short sentences <60 chars
        text = """This is a short sentence.
        
Another short line here.

Yet another tiny bit.

And one more line.

Finally the last one."""
        violations = check_anti_slop(text, "linkedin")
        assert any("Broetry cadence" in v for v in violations)

    def test_broetry_not_detected_normal_paragraphs(self):
        text = """This is a normal paragraph with multiple sentences. It explains something technical and has enough content to not be considered broetry.

Here is another paragraph that continues the discussion with more detail and substance."""
        violations = check_anti_slop(text, "linkedin")
        assert not any("Broetry cadence" in v for v in violations)

    # ── 6. Missing concrete anchor ────────────────────────────────────────────

    def test_missing_anchor_no_number_no_tool_no_url(self):
        text = "This is a generic post about AI without any specifics."
        violations = check_anti_slop(text, "linkedin")
        assert any("Missing concrete anchor" in v for v in violations)

    def test_anchor_present_with_number(self):
        text = "The model achieves 1000 tokens/sec on benchmark."
        violations = check_anti_slop(text, "linkedin")
        assert not any("Missing concrete anchor" in v for v in violations)

    def test_anchor_present_with_tool_name(self):
        text = "We used LangGraph to build the workflow."
        violations = check_anti_slop(text, "x")
        assert not any("Missing concrete anchor" in v for v in violations)

    def test_anchor_present_with_url(self):
        text = "Check out the paper at https://arxiv.org/abs/2602.01234"
        violations = check_anti_slop(text, "linkedin")
        assert not any("Missing concrete anchor" in v for v in violations)

    def test_anchor_present_with_pytorch(self):
        text = "Training with PyTorch 2.4 is faster."
        violations = check_anti_slop(text, "x")
        assert not any("Missing concrete anchor" in v for v in violations)

    def test_anchor_present_with_openai(self):
        text = "OpenAI released a new model today."
        violations = check_anti_slop(text, "linkedin")
        assert not any("Missing concrete anchor" in v for v in violations)

    # ── 7. Platform character limits ──────────────────────────────────────────

    def test_x_char_limit_280(self):
        text = "x" * 300
        violations = check_anti_slop(text, "x")
        assert any("exceeds 280 char limit" in v for v in violations)

    def test_x_char_ok_at_280(self):
        text = "x" * 280
        violations = check_anti_slop(text, "x")
        assert not any("exceeds 280" in v for v in violations)

    def test_linkedin_char_limit_3000(self):
        text = "x" * 3100
        violations = check_anti_slop(text, "linkedin")
        assert any("exceeds 3000 char limit" in v for v in violations)

    def test_linkedin_char_ok_at_3000(self):
        text = "x" * 3000
        violations = check_anti_slop(text, "linkedin")
        assert not any("exceeds 3000" in v for v in violations)

    # ── Combined scenarios ────────────────────────────────────────────────────

    def test_clean_text_passes_all_checks(self):
        text = "LangGraph v0.2 adds StateGraph for multi-agent orchestration. The conditional edges and checkpointing make it production-ready. We've tested it at 500+ req/s. Code: https://github.com/langchain-ai/langgraph"
        violations = check_anti_slop(text, "linkedin")
        assert violations == []

    def test_clean_x_thread_passes_all_checks(self):
        text = "1/3 LangGraph v0.2 introduces StateGraph for deterministic multi-agent workflows.\n\n2/3 Key features: conditional edges, retry policies, checkpointing.\n\n3/3 Benchmarks show 500+ req/s throughput. Source: https://github.com/langchain-ai/langgraph"
        violations = check_anti_slop(text, "x")
        assert violations == []


class TestAntiSlopIntegration:
    """Integration tests for anti-slop in critic workflow."""

    @pytest.mark.asyncio
    async def test_anti_slop_fails_before_llm_call(self, monkeypatch):
        """Verify that deterministic violations fail without LLM call in non-dry-run mode."""
        from src.nodes.critic import critic_node
        from src.schemas.models import (
            ContentPlan,
            ContentType,
            DraftAsset,
            EngineState,
            Platform,
            TrendBrief,
        )

        # Mock LLM client to fail if called (proving anti-slop stopped it first)
        called_llm = False

        async def _fail_if_called(*args, **kwargs):
            nonlocal called_llm
            called_llm = True
            raise AssertionError(
                "LLM should not be called when anti-slop violations exist!"
            )

        class _MockClient:
            acall_reason = _fail_if_called

        monkeypatch.setattr(
            "src.nodes.critic.get_llm_client", lambda *args, **kwargs: _MockClient()
        )
        monkeypatch.setattr(
            "src.nodes.critic.insert_critique_result", lambda *args: None
        )

        trend = TrendBrief.create(
            title="Test Trend",
            summary="Summary",
            source_url="https://example.com",
            source_platform="blog",
        )
        plan = ContentPlan(
            trend_brief=trend,
            angle="Test angle for engineering audience",
            target_platforms=[Platform.LINKEDIN],
            key_points=["Point 1", "Point 2"],
        )
        draft = DraftAsset(
            content_plan_id=trend.content_hash,
            platform=Platform.LINKEDIN,
            content_type=ContentType.LINKEDIN_POST,
            text="In today's fast-paced world, let's delve into this game-changer.",
            character_count=65,
        )
        # Non-dry-run: errors does NOT contain "DRY_RUN"
        state = EngineState(content_plan=plan, current_draft=draft, errors=[])
        result_state = await critic_node(state)

        assert not called_llm
        assert result_state.critique_result is not None
        assert result_state.critique_result.passed is False
        assert any(
            "Cliché AI buzzword" in issue
            for issue in result_state.critique_result.issues
        )

    @pytest.mark.asyncio
    async def test_dry_run_bypasses_anti_slop_gate(self, monkeypatch):
        """In dry-run mode, anti-slop gate should be skipped (LLM mock handles it)."""
        from src.nodes.critic import critic_node
        from src.schemas.models import (
            ContentPlan,
            ContentType,
            CritiqueResult,
            DraftAsset,
            EngineState,
            Platform,
            TrendBrief,
        )

        called_llm = False

        async def _mock_reason(*args, **kwargs):
            nonlocal called_llm
            called_llm = True
            return CritiqueResult(
                draft_id="d1",
                passed=True,
                issues=[],
                score_breakdown={
                    "grounding": 1.0,
                    "fluff": 1.0,
                    "length": 1.0,
                    "tone": 1.0,
                },
                retry_count=0,
                feedback_summary="Mock passed",
            )

        class _MockClient:
            acall_reason = _mock_reason

        monkeypatch.setattr(
            "src.nodes.critic.get_llm_client", lambda *args, **kwargs: _MockClient()
        )
        monkeypatch.setattr(
            "src.nodes.critic.insert_critique_result", lambda *args: None
        )

        trend = TrendBrief.create(
            title="Test Trend",
            summary="Summary",
            source_url="https://example.com",
            source_platform="blog",
        )
        plan = ContentPlan(
            trend_brief=trend,
            angle="Test angle for engineering audience",
            target_platforms=[Platform.LINKEDIN],
            key_points=["Point 1", "Point 2"],
        )
        draft = DraftAsset(
            content_plan_id=trend.content_hash,
            platform=Platform.LINKEDIN,
            content_type=ContentType.LINKEDIN_POST,
            text="In today's fast-paced world, let's delve into this game-changer.",
            character_count=65,
        )
        state = EngineState(content_plan=plan, current_draft=draft, errors=["DRY_RUN"])
        result_state = await critic_node(state)

        assert called_llm is True
        assert result_state.critique_result is not None
        assert result_state.critique_result.passed is True


class TestNoPublishGate:
    """Tests for FAILED_CRITIQUE no-publish gate."""

    def test_failed_critique_routes_to_end_never_publishes(self):
        """When critique fails after max retries, route to FAILED_CRITIQUE (END), not publisher."""
        from src.graph.workflow import should_retry_creator
        from src.schemas.models import CritiqueResult, EngineState

        state = EngineState()
        state.critique_result = CritiqueResult(
            draft_id="draft_bad",
            passed=False,
            issues=["Persistent anti-slop violations"],
            score_breakdown={"anti_slop": 0.0},
            retry_count=2,
            feedback_summary="Failed after max retries",
        )
        state.retry_count = 2

        next_node = should_retry_creator(state)
        assert next_node == "FAILED_CRITIQUE"
        assert next_node != "publisher"


class TestAIMLTopicFilter:
    """Tests for AI/ML relevance filter in HN and Researcher."""

    @pytest.mark.asyncio
    async def test_hn_drops_off_topic_finance_story(self):
        """Off-topic stories (e.g., billionaire/finance news) must be dropped before ranking."""
        from unittest.mock import AsyncMock, MagicMock

        import httpx

        from src.research.hn import fetch_hn_trends

        sample_hits = [
            {
                "objectID": "9999",
                "title": "UBS: 3,302 billionaires hold $14T in global wealth",
                "url": "https://example.com/finance/billionaires",
                "story_text": "Global wealth report from UBS bank.",
                "author": "finance_guy",
                "points": 500,
                "num_comments": 120,
                "created_at_i": 1770000000,
            },
            {
                "objectID": "8888",
                "title": "LangGraph v0.2: Stateful LLM Agent Orchestration",
                "url": "https://github.com/langchain-ai/langgraph",
                "story_text": "New release for multi-agent LLM workflows.",
                "author": "ml_eng",
                "points": 180,
                "num_comments": 45,
                "created_at_i": 1770000100,
            },
        ]

        mock_response = MagicMock(spec=httpx.Response)
        mock_response.status_code = 200
        mock_response.json.return_value = {"hits": sample_hits}

        client = AsyncMock(spec=httpx.AsyncClient)
        client.get.return_value = mock_response

        briefs = await fetch_hn_trends(queries=["LLM"], client=client)
        assert len(briefs) == 1
        assert briefs[0].title == "LangGraph v0.2: Stateful LLM Agent Orchestration"

    def test_researcher_ai_ml_filter(self):
        """Researcher _is_ai_ml_related must accept AI/ML topics and reject off-topic finance."""
        from src.nodes.researcher import _is_ai_ml_related

        assert (
            _is_ai_ml_related("LangGraph v0.2 Release", "Multi-agent LLM framework")
            is True
        )
        assert (
            _is_ai_ml_related("PyTorch 2.4 Benchmark", "Faster GPU inference") is True
        )
        assert (
            _is_ai_ml_related("UBS: 3,302 billionaires", "Global banking wealth report")
            is False
        )


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
