"""
Content Engine V1 — LLM Client Wrapper

Thin OpenAI-compatible client for local LiteLLM proxy at http://127.0.0.1:4000/v1
Supports structured Pydantic v2 JSON parsing and mock/dry-run mode for testing.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from typing import Any, TypeVar

from openai import AsyncOpenAI, OpenAI
from pydantic import BaseModel, ValidationError

# Type variable for Pydantic models
T = TypeVar("T", bound=BaseModel)


@dataclass(frozen=True)
class LLMConfig:
    """Configuration for LLM client."""

    base_url: str = "http://127.0.0.1:4000/v1"
    api_key: str = ""  # Filled from env at runtime
    timeout_seconds: float = 60.0
    max_retries: int = 1

    @classmethod
    def from_env(cls) -> LLMConfig:
        """Load config from environment variables."""
        master_key = os.environ.get("LITELLM_MASTER_KEY", "")
        base_url = os.environ.get("LITELLM_BASE_URL", "http://127.0.0.1:4000/v1")
        return cls(base_url=base_url, api_key=master_key)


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
        # Detect task type from prompt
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
                                            "text": "🚀 LangGraph vs AutoGen vs CrewAI: Choosing the right multi-agent framework\n\nAfter building production systems with all three, here's my breakdown:\n\n🔹 LangGraph: Stateful, deterministic, perfect for workflows with clear steps\n🔹 AutoGen: Conversational, flexible, great for open-ended problem solving\n🔹 CrewAI: High-level, fast to prototype, but less control over execution\n\nKey insight: Match the framework to your control needs, not just hype.\n\n#AIAgents #LangGraph #AutoGen #CrewAI #MultiAgentSystems",
                                            "media_paths": [],
                                            "character_count": 580,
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
    Production LLM client wrapping OpenAI-compatible LiteLLM proxy.
    Provides typed calls for 'fast' and 'reason' model aliases with Pydantic parsing.
    """

    def __init__(
        self,
        config: LLMConfig | None = None,
        dry_run: bool = False,
    ) -> None:
        self.config = config or LLMConfig.from_env()
        self.dry_run = dry_run
        self._mock = MockLLMClient() if dry_run else None

        if not dry_run:
            if not self.config.api_key:
                raise ValueError(
                    "LITELLM_MASTER_KEY not set in environment. "
                    "Set it in Windows User env vars or pass dry_run=True for testing."
                )
            self._client = OpenAI(
                base_url=self.config.base_url,
                api_key=self.config.api_key,
                timeout=self.config.timeout_seconds,
                max_retries=self.config.max_retries,
            )
            self._async_client = AsyncOpenAI(
                base_url=self.config.base_url,
                api_key=self.config.api_key,
                timeout=self.config.timeout_seconds,
                max_retries=self.config.max_retries,
            )
        else:
            self._client = None
            self._async_client = None

    # --- Fast Model (Groq) ---

    def call_fast(
        self,
        messages: list[dict[str, str]],
        response_model: type[T] | None = None,
        max_tokens: int = 1024,
        temperature: float = 0.0,
    ) -> T | str:
        """
        Call the 'fast' model alias (Groq) for extraction, formatting, JSON tasks.
        Returns parsed Pydantic model if response_model provided, else raw text.
        """
        response = self._chat_completion(
            model="fast",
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
            model="fast",
            messages=messages,
            max_tokens=max_tokens,
            temperature=temperature,
            response_format={"type": "json_object"} if response_model else None,
        )
        return self._parse_response(response, response_model)

    # --- Reason Model (Nemotron) ---

    def call_reason(
        self,
        messages: list[dict[str, str]],
        response_model: type[T] | None = None,
        max_tokens: int = 2048,
        temperature: float = 0.0,
    ) -> T | str:
        """
        Call the 'reason' model alias (NVIDIA Nemotron) for planning, critique, verification.
        IMPORTANT: Always use max_tokens >= 512 to avoid reasoning-token truncation.
        Returns parsed Pydantic model if response_model provided, else raw text.
        """
        if max_tokens < 512:
            raise ValueError(
                f"max_tokens must be >= 512 for reason model (Nemotron), got {max_tokens}. "
                "Small caps get consumed by internal reasoning traces."
            )

        response = self._chat_completion(
            model="reason",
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
                f"max_tokens must be >= 512 for reason model (Nemotron), got {max_tokens}."
            )

        response = await self._achat_completion(
            model="reason",
            messages=messages,
            max_tokens=max_tokens,
            temperature=temperature,
            response_format={"type": "json_object"} if response_model else None,
        )
        return self._parse_response(response, response_model)

    # --- Internal Helpers ---

    def _chat_completion(
        self,
        model: str,
        messages: list[dict[str, str]],
        max_tokens: int | None = None,
        temperature: float = 0.0,
        response_format: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Sync chat completion (mock or real)."""
        if self.dry_run:
            return self._mock.chat_completion(
                model=model,
                messages=messages,
                max_tokens=max_tokens,
                temperature=temperature,
                response_format=response_format,
            )
        kwargs: dict[str, Any] = {
            "model": model,
            "messages": messages,
            "temperature": temperature,
        }
        if max_tokens:
            kwargs["max_tokens"] = max_tokens
        if response_format:
            kwargs["response_format"] = response_format
        completion = self._client.chat.completions.create(**kwargs)
        return completion.model_dump()

    async def _achat_completion(
        self,
        model: str,
        messages: list[dict[str, str]],
        max_tokens: int | None = None,
        temperature: float = 0.0,
        response_format: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Async chat completion (mock or real)."""
        if self.dry_run:
            return await self._mock.achat_completion(
                model=model,
                messages=messages,
                max_tokens=max_tokens,
                temperature=temperature,
                response_format=response_format,
            )
        kwargs: dict[str, Any] = {
            "model": model,
            "messages": messages,
            "temperature": temperature,
        }
        if max_tokens:
            kwargs["max_tokens"] = max_tokens
        if response_format:
            kwargs["response_format"] = response_format
        completion = await self._async_client.chat.completions.create(**kwargs)
        return completion.model_dump()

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
            raise ValueError(f"Failed to parse LLM response: {e}\nResponse: {response}")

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
