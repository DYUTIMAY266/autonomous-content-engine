"""
Content Engine V1 — LLM Client Wrapper

Thin OpenAI-compatible client for LLM proxy (LiteLLM, etc.) at LLM_BASE_URL.
Supports structured Pydantic v2 JSON parsing, mock/dry-run mode, and guardrails.

Environment-driven model routing:
- LLM_BASE_URL, LLM_API_KEY, FAST_MODEL, REASON_MODEL
- MAX_INPUT_CHARS, MAX_OUTPUT_TOKENS, LLM_MAX_RETRIES
- Guardrails: input/output validation, PII/secret redaction, exponential backoff
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, TypeVar

from openai import AsyncOpenAI, OpenAI
from pydantic import BaseModel, ValidationError

from src.core.llm_guardrails import (
    clamp_temperature,
    get_guardrail_config,
    reset_guardrail_config,
    retry_with_backoff,
    safe_log,
    validate_messages,
    validate_response,
)

# Type variable for Pydantic models
T = TypeVar("T", bound=BaseModel)


@dataclass(frozen=True)
class LLMConfig:
    """Configuration for LLM client (loaded from guardrails config)."""

    base_url: str
    api_key: str
    fast_model: str
    reason_model: str
    timeout_seconds: float = 60.0

    @classmethod
    def from_guardrails(cls) -> LLMConfig:
        """Load config from centralized guardrails configuration."""
        config = get_guardrail_config()
        return cls(
            base_url=config.llm_base_url,
            api_key=config.llm_api_key,
            fast_model=config.fast_model,
            reason_model=config.reason_model,
            timeout_seconds=60.0,
        )


class MockLLMClient:
    """
    Mock LLM client for dry-run mode and offline testing.
    Returns deterministic fixture responses based on the model alias.
    """

    def __init__(self) -> None:
        self.call_log: list[dict[str, Any]] = []

    def _fixture_response(
        self, model_alias: str, messages: list[dict[str, str]]
    ) -> dict[str, Any]:
        """Generate deterministic mock response based on model and prompt."""
        # Extract key info from last user message
        user_content = ""
        for m in reversed(messages):
            if m.get("role") == "user":
                user_content = m.get("content", "")
                break

        self.call_log.append(
            {"model": model_alias, "messages": messages, "user_content": user_content}
        )

        # Route to appropriate fixture based on model alias
        if model_alias == "fast":
            return self._fast_fixture(user_content)
        elif model_alias == "reason":
            return self._reason_fixture(user_content)
        else:
            return self._generic_fixture(model_alias, user_content)

    def _fast_fixture(self, user_content: str) -> dict[str, Any]:
        """Mock response for fast model (extraction, formatting, JSON)."""
        if "trend" in user_content.lower() or "research" in user_content.lower():
            return {
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {
                                    "trend_briefs": [
                                        {
                                            "title": "Mock Trend: AI Agent Architectures",
                                            "summary": "Comparison of LangGraph vs AutoGen vs CrewAI for multi-agent systems.",
                                            "source_url": "https://example.com/mock-trend-1",
                                            "source_platform": "blog",
                                            "author": "Mock Author",
                                            "published_at": "2026-01-15T10:00:00Z",
                                            "engagement_signals": {
                                                "views": 1500,
                                                "likes": 200,
                                            },
                                            "novelty_score": 0.8,
                                            "audience_fit_score": 0.9,
                                        }
                                    ]
                                }
                            ),
                            "role": "assistant",
                        }
                    }
                ],
                "usage": {
                    "prompt_tokens": 100,
                    "completion_tokens": 200,
                    "total_tokens": 300,
                },
            }
        elif "json" in user_content.lower() or "extract" in user_content.lower():
            return {
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {
                                    "extracted_data": {"key": "mock_value"},
                                    "status": "success",
                                }
                            ),
                            "role": "assistant",
                        }
                    }
                ],
                "usage": {
                    "prompt_tokens": 50,
                    "completion_tokens": 100,
                    "total_tokens": 150,
                },
            }
        else:
            return {
                "choices": [
                    {
                        "message": {
                            "content": "Mock fast model response for: "
                            + user_content[:100],
                            "role": "assistant",
                        }
                    }
                ],
                "usage": {
                    "prompt_tokens": 50,
                    "completion_tokens": 50,
                    "total_tokens": 100,
                },
            }

    def _reason_fixture(self, user_content: str) -> dict[str, Any]:
        """Mock response for reason model (planning, critique, verification)."""
        user_lower = user_content.lower()
        # Check critic first since its prompt contains "Audit" and "Draft"
        if "critic" in user_lower or "critique" in user_lower or "audit" in user_lower:
            return {
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {
                                    "draft_id": "mock_draft_id",
                                    "passed": True,
                                    "issues": [],
                                    "score_breakdown": {
                                        "grounding": 0.95,
                                        "fluff": 0.9,
                                        "length": 1.0,
                                        "tone": 0.85,
                                    },
                                    "retry_count": 0,
                                    "feedback_summary": "Draft is well-grounded, concise, and matches platform tone. Approved for publishing.",
                                }
                            ),
                            "role": "assistant",
                        }
                    }
                ],
                "usage": {
                    "prompt_tokens": 200,
                    "completion_tokens": 300,
                    "total_tokens": 500,
                },
            }
        # Check creator (its prompt contains "plan" and "ContentPlan" and "draft")
        elif "creator" in user_lower or (
            "draft" in user_lower and "audit" not in user_lower
        ):
            return {
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {
                                    "drafts": [
                                        {
                                            "platform": "linkedin",
                                            "content_type": "linkedin_post",
                                            "text": "LangGraph vs AutoGen vs CrewAI: Choosing the right multi-agent framework\n\nAfter building production systems with all three, here is the breakdown:\n\n- LangGraph: Stateful, deterministic, perfect for workflows with clear steps\n- AutoGen: Conversational, flexible, great for open-ended problem solving\n- CrewAI: High-level, fast to prototype, but less control over execution\n\nKey insight: Match the framework to your control needs, not just hype.\n\n#LangGraph #AutoGen #CrewAI",
                                            "media_paths": [],
                                            "character_count": 472,
                                        },
                                        {
                                            "platform": "x",
                                            "content_type": "x_thread",
                                            "text": "1/5 LangGraph vs AutoGen vs CrewAI — which multi-agent framework should you choose?\n\n2/5 LangGraph = Stateful orchestration. Define nodes, edges, state. Deterministic. Best for: workflows, pipelines, anything needing auditability.\n\n3/5 AutoGen = Conversational agents. GroupChat, nested chats. Flexible. Best for: open-ended tasks, coding agents, research.\n\n4/5 CrewAI = Role-based crews. Process-driven. Fast prototyping. Best for: quick MVPs, content pipelines, less custom logic.\n\n5/5 Verdict: Need control & auditability? LangGraph. Need flexibility? AutoGen. Need speed? CrewAI. Pick the tool, not the hype.",
                                            "media_paths": [],
                                            "character_count": 890,
                                        },
                                    ]
                                }
                            ),
                            "role": "assistant",
                        }
                    }
                ],
                "usage": {
                    "prompt_tokens": 300,
                    "completion_tokens": 800,
                    "total_tokens": 1100,
                },
            }
        elif "supervisor" in user_lower or "trends to evaluate" in user_lower:
            return {
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {
                                    "angle": "Deep dive into LangGraph's stateful orchestration vs AutoGen's conversation-driven approach",
                                    "target_platforms": ["linkedin", "x"],
                                    "key_points": [
                                        "LangGraph's StateGraph enables deterministic workflows",
                                        "AutoGen excels at conversational agent patterns",
                                        "CrewAI offers higher-level abstractions but less control",
                                    ],
                                    "visual_prompt": "Architecture diagram: three boxes (LangGraph, AutoGen, CrewAI) with arrows showing data flow",
                                    "priority": 8,
                                }
                            ),
                            "role": "assistant",
                        }
                    }
                ],
                "usage": {
                    "prompt_tokens": 200,
                    "completion_tokens": 500,
                    "total_tokens": 700,
                },
            }
        else:
            return {
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {
                                    "result": "mock_reason_response",
                                    "details": user_content[:200],
                                }
                            ),
                            "role": "assistant",
                        }
                    }
                ],
                "usage": {
                    "prompt_tokens": 100,
                    "completion_tokens": 200,
                    "total_tokens": 300,
                },
            }

    def _generic_fixture(self, model_alias: str, user_content: str) -> dict[str, Any]:
        """Generic fallback fixture."""
        return {
            "choices": [
                {
                    "message": {
                        "content": f"Mock {model_alias} response: {user_content[:100]}",
                        "role": "assistant",
                    }
                }
            ],
            "usage": {
                "prompt_tokens": 50,
                "completion_tokens": 50,
                "total_tokens": 100,
            },
        }

    def chat_completion(
        self,
        model: str,
        messages: list[dict[str, str]],
        response_format: dict[str, Any] | None = None,
        max_tokens: int | None = None,
        temperature: float = 0.0,
    ) -> dict[str, Any]:
        """Sync mock completion."""
        return self._fixture_response(model, messages)

    async def achat_completion(
        self,
        model: str,
        messages: list[dict[str, str]],
        response_format: dict[str, Any] | None = None,
        max_tokens: int | None = None,
        temperature: float = 0.0,
    ) -> dict[str, Any]:
        """Async mock completion."""
        return self._fixture_response(model, messages)


class LLMClient:
    """
    Production LLM client wrapping OpenAI-compatible proxy.
    Provides typed calls for 'fast' and 'reason' model aliases with Pydantic parsing.
    Integrates guardrails: validation, retries, redaction, temperature clamping.
    """

    def __init__(
        self,
        config: LLMConfig | None = None,
        dry_run: bool = False,
    ) -> None:
        self.config = config or LLMConfig.from_guardrails()
        self.dry_run = dry_run
        self._mock = MockLLMClient() if dry_run else None

        if not dry_run:
            if not self.config.api_key:
                raise ValueError(
                    "LLM_API_KEY not set in environment. "
                    "Set it in your environment or pass dry_run=True for testing."
                )
            self._client = OpenAI(
                base_url=self.config.base_url,
                api_key=self.config.api_key,
                timeout=self.config.timeout_seconds,
                max_retries=0,  # We handle retries via guardrails
            )
            self._async_client = AsyncOpenAI(
                base_url=self.config.base_url,
                api_key=self.config.api_key,
                timeout=self.config.timeout_seconds,
                max_retries=0,
            )
        else:
            self._client = None
            self._async_client = None

    # --- Fast Model ---

    def call_fast(
        self,
        messages: list[dict[str, str]],
        response_model: type[T] | None = None,
        max_tokens: int = 1024,
        temperature: float = 0.0,
    ) -> T | str:
        """
        Call the 'fast' model alias for extraction, formatting, JSON tasks.
        Returns parsed Pydantic model if response_model provided, else raw text.
        """
        response = self._chat_completion(
            model=self.config.fast_model,
            messages=messages,
            max_tokens=max_tokens,
            temperature=temperature,
            response_format={"type": "json_object"} if response_model else None,
        )
        return self._parse_response(response, response_model)

    async def acall_fast(
        self,
        messages: list[dict[str, str]],
        response_model: type[T] | None = None,
        max_tokens: int = 1024,
        temperature: float = 0.0,
    ) -> T | str:
        """Async version of call_fast."""
        response = await self._achat_completion(
            model=self.config.fast_model,
            messages=messages,
            max_tokens=max_tokens,
            temperature=temperature,
            response_format={"type": "json_object"} if response_model else None,
        )
        return self._parse_response(response, response_model)

    # --- Reason Model ---

    def call_reason(
        self,
        messages: list[dict[str, str]],
        response_model: type[T] | None = None,
        max_tokens: int = 2048,
        temperature: float = 0.0,
    ) -> T | str:
        """
        Call the 'reason' model alias for planning, critique, verification.
        IMPORTANT: Always use max_tokens >= 512 to avoid reasoning-token truncation.
        Returns parsed Pydantic model if response_model provided, else raw text.
        """
        if max_tokens < 512:
            raise ValueError(
                f"max_tokens must be >= 512 for reason model, got {max_tokens}. "
                "Small caps get consumed by internal reasoning traces."
            )

        response = self._chat_completion(
            model=self.config.reason_model,
            messages=messages,
            max_tokens=max_tokens,
            temperature=temperature,
            response_format={"type": "json_object"} if response_model else None,
        )
        return self._parse_response(response, response_model)

    async def acall_reason(
        self,
        messages: list[dict[str, str]],
        response_model: type[T] | None = None,
        max_tokens: int = 2048,
        temperature: float = 0.0,
    ) -> T | str:
        """Async version of call_reason."""
        if max_tokens < 512:
            raise ValueError(
                f"max_tokens must be >= 512 for reason model, got {max_tokens}."
            )

        response = await self._achat_completion(
            model=self.config.reason_model,
            messages=messages,
            max_tokens=max_tokens,
            temperature=temperature,
            response_format={"type": "json_object"} if response_model else None,
        )
        return self._parse_response(response, response_model)

    # --- Internal Helpers with Guardrails ---

    @retry_with_backoff()
    def _chat_completion(
        self,
        model: str,
        messages: list[dict[str, str]],
        max_tokens: int | None = None,
        temperature: float = 0.0,
        response_format: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Sync chat completion with guardrails (validation, retries, redaction)."""
        # Validate input
        validated_messages = validate_messages(messages)
        clamped_temp = clamp_temperature(temperature)

        if self.dry_run:
            # In dry-run, pass logical model alias ("fast" or "reason") to mock
            mock_model = "fast" if model == self.config.fast_model else "reason"
            return self._mock.chat_completion(
                model=mock_model,
                messages=[m.model_dump() for m in validated_messages.messages],
                max_tokens=max_tokens,
                temperature=clamped_temp,
                response_format=response_format,
            )

        kwargs: dict[str, Any] = {
            "model": model,
            "messages": [m.model_dump() for m in validated_messages.messages],
            "temperature": clamped_temp,
        }
        if max_tokens:
            kwargs["max_tokens"] = max_tokens
        if response_format:
            kwargs["response_format"] = response_format

        completion = self._client.chat.completions.create(**kwargs)
        response_dict = completion.model_dump()

        # Validate output
        return validate_response(response_dict)

    @retry_with_backoff()
    async def _achat_completion(
        self,
        model: str,
        messages: list[dict[str, str]],
        max_tokens: int | None = None,
        temperature: float = 0.0,
        response_format: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Async chat completion with guardrails (validation, retries, redaction)."""
        # Validate input
        validated_messages = validate_messages(messages)
        clamped_temp = clamp_temperature(temperature)

        if self.dry_run:
            # In dry-run, pass logical model alias ("fast" or "reason") to mock
            mock_model = "fast" if model == self.config.fast_model else "reason"
            return await self._mock.achat_completion(
                model=mock_model,
                messages=[m.model_dump() for m in validated_messages.messages],
                max_tokens=max_tokens,
                temperature=clamped_temp,
                response_format=response_format,
            )

        kwargs: dict[str, Any] = {
            "model": model,
            "messages": [m.model_dump() for m in validated_messages.messages],
            "temperature": clamped_temp,
        }
        if max_tokens:
            kwargs["max_tokens"] = max_tokens
        if response_format:
            kwargs["response_format"] = response_format

        completion = await self._async_client.chat.completions.create(**kwargs)
        response_dict = completion.model_dump()

        # Validate output
        return validate_response(response_dict)

    def _parse_response(
        self, response: dict[str, Any], response_model: type[T] | None
    ) -> T | str:
        """Parse response content into Pydantic model or return raw text."""
        try:
            content = response["choices"][0]["message"]["content"]
            if response_model:
                return response_model.model_validate_json(content)
            return content
        except (KeyError, IndexError, ValidationError, json.JSONDecodeError) as e:
            raise ValueError(
                f"Failed to parse LLM response: {e}\nResponse: {safe_log(str(response))}"
            )

    @property
    def mock_call_log(self) -> list[dict[str, Any]]:
        """Access mock call log (dry-run mode only)."""
        if self.dry_run and self._mock:
            return self._mock.call_log
        return []


# Global client instance (lazy initialization)
_client: LLMClient | None = None


def get_llm_client(dry_run: bool = False) -> LLMClient:
    """Get or create the global LLM client."""
    global _client
    if _client is None or _client.dry_run != dry_run:
        _client = LLMClient(dry_run=dry_run)
    return _client


def reset_llm_client() -> None:
    """Reset global client (useful for tests)."""
    global _client
    _client = None
    reset_guardrail_config()
