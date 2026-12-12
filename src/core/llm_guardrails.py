"""
Content Engine V1 — LLM Guardrails (Pydantic v2)

Provides input/output validation, bounded retries, PII/secret redaction,
and deterministic configuration for all LLM interactions.

Architecture:
- LLMGuardrailConfig: Centralized configuration via environment variables
- LLMInputValidator: Validates and sanitizes messages before sending
- LLMOutputValidator: Validates and redacts LLM responses
- retry_with_backoff: Exponential backoff with jitter (max LLM_MAX_RETRIES)
"""

from __future__ import annotations

import logging
import os
import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from functools import wraps
from typing import Any, TypeVar

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from pydantic_core import PydanticCustomError

logger = logging.getLogger(__name__)

T = TypeVar("T")


# ══════════════════════════════════════════════════════════════════════════════
# CONFIGURATION
# ══════════════════════════════════════════════════════════════════════════════


class LLMGuardrailConfig(BaseModel):
    """
    Centralized guardrail configuration loaded from environment variables.

    All values have safe defaults and are validated at startup.
    """

    model_config = ConfigDict(
        extra="forbid",
        frozen=True,
        validate_assignment=True,
    )

    # Model routing
    llm_base_url: str = Field(
        default="http://127.0.0.1:4000/v1",
        description="OpenAI-compatible LLM proxy base URL",
    )
    llm_api_key: str = Field(
        default="",
        description="API key for LLM proxy (empty = dry-run/mock mode)",
    )
    fast_model: str = Field(
        default="groq/llama-3.3-70b-versatile",
        description="Fast model alias for extraction/formatting/JSON",
    )
    reason_model: str = Field(
        default="nvidia/nemotron-3-ultra-550b-a55b",
        description="Reason model alias for planning/critique/verification",
    )

    # Input/Output bounds
    max_input_chars: int = Field(
        default=100_000,
        ge=1000,
        le=1_000_000,
        description="Maximum input characters per request",
    )
    max_output_tokens: int = Field(
        default=8192,
        ge=256,
        le=32768,
        description="Maximum output tokens per request",
    )

    # Retry policy
    llm_max_retries: int = Field(
        default=2,
        ge=0,
        le=5,
        description="Maximum retries for LLM calls (exponential backoff)",
    )
    llm_retry_base_delay: float = Field(
        default=1.0,
        ge=0.1,
        le=30.0,
        description="Base delay in seconds for exponential backoff",
    )
    llm_retry_max_delay: float = Field(
        default=30.0,
        ge=1.0,
        le=300.0,
        description="Maximum delay in seconds for retries",
    )

    # PII/Secret redaction
    enable_pii_redaction: bool = Field(
        default=True,
        description="Enable PII and secret redaction in logs",
    )
    enable_secret_redaction: bool = Field(
        default=True,
        description="Enable secret/API key redaction in logs",
    )

    # Temperature bounds (enforced on all calls)
    min_temperature: float = Field(
        default=0.0,
        ge=0.0,
        le=2.0,
    )
    max_temperature: float = Field(
        default=1.0,
        ge=0.0,
        le=2.0,
    )

    @classmethod
    def from_env(cls) -> LLMGuardrailConfig:
        """Load configuration from environment variables."""
        return cls(
            llm_base_url=os.environ.get("LLM_BASE_URL", "http://127.0.0.1:4000/v1"),
            llm_api_key=os.environ.get("LLM_API_KEY", ""),
            fast_model=os.environ.get("FAST_MODEL", "groq/llama-3.3-70b-versatile"),
            reason_model=os.environ.get("REASON_MODEL", "nvidia/nemotron-3-ultra-550b-a55b"),
            max_input_chars=int(os.environ.get("MAX_INPUT_CHARS", "100000")),
            max_output_tokens=int(os.environ.get("MAX_OUTPUT_TOKENS", "8192")),
            llm_max_retries=int(os.environ.get("LLM_MAX_RETRIES", "2")),
            llm_retry_base_delay=float(os.environ.get("LLM_RETRY_BASE_DELAY", "1.0")),
            llm_retry_max_delay=float(os.environ.get("LLM_RETRY_MAX_DELAY", "30.0")),
            enable_pii_redaction=os.environ.get("ENABLE_PII_REDACTION", "true").lower() == "true",
            enable_secret_redaction=os.environ.get("ENABLE_SECRET_REDACTION", "true").lower() == "true",
            min_temperature=float(os.environ.get("MIN_TEMPERATURE", "0.0")),
            max_temperature=float(os.environ.get("MAX_TEMPERATURE", "1.0")),
        )

    @field_validator("llm_base_url")
    @classmethod
    def _validate_base_url(cls, v: str) -> str:
        if not v.startswith(("http://", "https://")):
            raise PydanticCustomError(
                "invalid_base_url",
                "LLM_BASE_URL must start with http:// or https://",
                {"value": v},
            )
        return v

    @field_validator("fast_model", "reason_model")
    @classmethod
    def _validate_model_alias(cls, v: str) -> str:
        if not v or not v.strip():
            raise PydanticCustomError(
                "empty_model_alias",
                "Model alias cannot be empty",
                {"value": v},
            )
        return v.strip()

    @model_validator(mode="after")
    def _validate_temperature_bounds(self) -> LLMGuardrailConfig:
        if self.min_temperature > self.max_temperature:
            raise PydanticCustomError(
                "invalid_temperature_bounds",
                "min_temperature must be <= max_temperature",
                {"min": self.min_temperature, "max": self.max_temperature},
            )
        return self


# Global config instance (lazy-loaded)
_config: LLMGuardrailConfig | None = None


def get_guardrail_config() -> LLMGuardrailConfig:
    """Get or create the global guardrail configuration."""
    global _config
    if _config is None:
        _config = LLMGuardrailConfig.from_env()
    return _config


def reset_guardrail_config() -> None:
    """Reset global config (useful for tests)."""
    global _config
    _config = None


# ══════════════════════════════════════════════════════════════════════════════
# PII / SECRET REDACTION
# ══════════════════════════════════════════════════════════════════════════════


# Pre-compiled patterns for performance
# Order matters: more specific patterns first
SECRET_PATTERNS = [
    # Anthropic keys (sk-ant-...) - check before generic OpenAI pattern
    (re.compile(r"(sk-ant-[a-zA-Z0-9_-]{32,})"), "sk-ant-***"),
    # OpenAI project keys (sk-proj-...)
    (re.compile(r"(sk-proj-[a-zA-Z0-9_-]{32,})"), "sk-proj-***"),
    # Generic OpenAI keys (sk-...) - allow hyphens and underscores
    (re.compile(r"(sk-[a-zA-Z0-9_-]{16,})"), "sk-***"),
    # Bearer tokens
    (re.compile(r"(Bearer\s+[a-zA-Z0-9._-]{20,})"), "Bearer ***"),
    # Generic API keys
    (re.compile(r"(api[_-]?key[\"']?\s*[:=]\s*[\"']?[a-zA-Z0-9._-]{16,})"), "api_key=***"),
    # GitHub tokens (ghp_, ghs_, gho_, ghu_, ghr_, github_pat_)
    (re.compile(r"(gh[pousr]_[a-zA-Z0-9]{20,})"), "gh_**"),
    (re.compile(r"(github_pat_[a-zA-Z0-9_]{20,})"), "github_pat_**"),
    # Generic secrets (key=value patterns)
    (re.compile(r"(secret[\"']?\s*[:=]\s*[\"']?[a-zA-Z0-9._-]{16,})"), "secret=***"),
    (re.compile(r"(password[\"']?\s*[:=]\s*[\"']?[a-zA-Z0-9._-]{8,})"), "password=***"),
    # JWT tokens
    (re.compile(r"(eyJ[a-zA-Z0-9_-]+\.eyJ[a-zA-Z0-9_-]+\.[a-zA-Z0-9_-]+)"), "jwt.***"),
]

PII_PATTERNS = [
    # Email addresses
    (re.compile(r"\b[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}\b"), "[EMAIL]"),
    # Phone numbers (various formats)
    (re.compile(r"\b(?:\+?1[-.\s]?)?\(?\d{3}\)?[-.\s]?\d{3}[-.\s]?\d{4}\b"), "[PHONE]"),
    # Credit card numbers (basic Luhn-agnostic detection)
    (re.compile(r"\b\d{4}[-.\s]?\d{4}[-.\s]?\d{4}[-.\s]?\d{4}\b"), "[CARD]"),
    # SSN (US)
    (re.compile(r"\b\d{3}-\d{2}-\d{4}\b"), "[SSN]"),
    # IP addresses
    (re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b"), "[IP]"),
]


def redact_secrets(text: str) -> str:
    """Redact API keys, tokens, and secrets from text."""
    if not text:
        return text
    result = text
    for pattern, replacement in SECRET_PATTERNS:
        result = pattern.sub(replacement, result)
    return result


def redact_pii(text: str) -> str:
    """Redact personally identifiable information from text."""
    if not text:
        return text
    result = text
    for pattern, replacement in PII_PATTERNS:
        result = pattern.sub(replacement, result)
    return result


def redact_all(text: str) -> str:
    """Apply all redaction rules."""
    config = get_guardrail_config()
    result = text
    if config.enable_secret_redaction:
        result = redact_secrets(result)
    if config.enable_pii_redaction:
        result = redact_pii(result)
    return result


def safe_log(text: str, max_chars: int = 500) -> str:
    """Produce a safe, truncated log string with redaction."""
    if not text:
        return ""
    redacted = redact_all(text)
    if len(redacted) > max_chars:
        return redacted[:max_chars] + "...[truncated]"
    return redacted


# ══════════════════════════════════════════════════════════════════════════════
# INPUT VALIDATION
# ══════════════════════════════════════════════════════════════════════════════


class ValidatedMessage(BaseModel):
    """A single validated message for LLM input."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    role: str = Field(pattern=r"^(system|user|assistant|tool)$")
    content: str = Field(min_length=1)

    @field_validator("content")
    @classmethod
    def _validate_content_length(cls, v: str) -> str:
        config = get_guardrail_config()
        if len(v) > config.max_input_chars:
            raise PydanticCustomError(
                "input_too_long",
                f"Message content exceeds {config.max_input_chars} characters",
                {"length": len(v), "max": config.max_input_chars},
            )
        return v


class ValidatedMessages(BaseModel):
    """Validated list of messages for LLM input."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    messages: list[ValidatedMessage] = Field(min_length=1)

    @model_validator(mode="after")
    def _validate_total_length(self) -> ValidatedMessages:
        config = get_guardrail_config()
        total_chars = sum(len(m.content) for m in self.messages)
        if total_chars > config.max_input_chars:
            raise PydanticCustomError(
                "total_input_too_long",
                f"Total input exceeds {config.max_input_chars} characters",
                {"total": total_chars, "max": config.max_input_chars},
            )
        return self


def validate_messages(messages: list[dict[str, str]]) -> ValidatedMessages:
    """
    Validate and sanitize messages before sending to LLM.

    Raises:
        ValidationError: If messages fail validation (length, format, etc.)
    """
    return ValidatedMessages(messages=messages)


# ══════════════════════════════════════════════════════════════════════════════
# OUTPUT VALIDATION
# ══════════════════════════════════════════════════════════════════════════════


class LLMResponse(BaseModel):
    """Validated LLM response structure."""

    model_config = ConfigDict(extra="forbid")

    content: str
    usage: dict[str, int] | None = None
    model: str | None = None
    finish_reason: str | None = None

    @field_validator("content")
    @classmethod
    def _validate_output_length(cls, v: str) -> str:
        config = get_guardrail_config()
        # Rough token estimate: 1 token ≈ 4 chars
        estimated_tokens = len(v) / 4
        if estimated_tokens > config.max_output_tokens:
            raise PydanticCustomError(
                "output_too_long",
                f"Response exceeds {config.max_output_tokens} token limit",
                {"estimated_tokens": estimated_tokens, "max": config.max_output_tokens},
            )
        return v


def validate_response(response: dict[str, Any]) -> LLMResponse:
    """Validate LLM response structure and bounds."""
    return LLMResponse.model_validate(response)


# ══════════════════════════════════════════════════════════════════════════════
# RETRY WITH EXPONENTIAL BACKOFF
# ══════════════════════════════════════════════════════════════════════════════


@dataclass(frozen=True)
class RetryPolicy:
    """Retry policy configuration."""

    max_retries: int = 2
    base_delay: float = 1.0
    max_delay: float = 30.0
    exponential_base: float = 2.0
    jitter: float = 0.1


def get_retry_policy() -> RetryPolicy:
    """Get retry policy from global config."""
    config = get_guardrail_config()
    return RetryPolicy(
        max_retries=config.llm_max_retries,
        base_delay=config.llm_retry_base_delay,
        max_delay=config.llm_retry_max_delay,
    )


def retry_with_backoff(
    policy: RetryPolicy | None = None,
    retryable_exceptions: tuple[type[Exception], ...] = (Exception,),
) -> Callable[[Callable[..., T]], Callable[..., T]]:
    """
    Decorator for exponential backoff retry with jitter.

    Args:
        policy: RetryPolicy instance (defaults to global config)
        retryable_exceptions: Exception types to catch and retry

    Usage:
        @retry_with_backoff()
        async def call_llm(...):
            ...
    """
    if policy is None:
        policy = get_retry_policy()

    def decorator(func: Callable[..., T]) -> Callable[..., T]:
        @wraps(func)
        async def async_wrapper(*args: Any, **kwargs: Any) -> T:
            last_exception = None
            for attempt in range(policy.max_retries + 1):
                try:
                    return await func(*args, **kwargs)
                except retryable_exceptions as e:
                    last_exception = e
                    if attempt < policy.max_retries:
                        delay = min(
                            policy.base_delay * (policy.exponential_base ** attempt),
                            policy.max_delay,
                        )
                        # Add jitter
                        import random
                        delay *= (1 + random.uniform(-policy.jitter, policy.jitter))  # nosec B311 - not crypto, retry jitter
                        logger.warning(
                            f"LLM call failed (attempt {attempt + 1}/{policy.max_retries + 1}): "
                            f"{safe_log(str(e))}. Retrying in {delay:.2f}s..."
                        )
                        await asyncio.sleep(delay)
                    else:
                        logger.error(
                            f"LLM call failed after {policy.max_retries + 1} attempts: "
                            f"{safe_log(str(last_exception))}"
                        )
            raise last_exception

        @wraps(func)
        def sync_wrapper(*args: Any, **kwargs: Any) -> T:
            last_exception = None
            for attempt in range(policy.max_retries + 1):
                try:
                    return func(*args, **kwargs)
                except retryable_exceptions as e:
                    last_exception = e
                    if attempt < policy.max_retries:
                        delay = min(
                            policy.base_delay * (policy.exponential_base ** attempt),
                            policy.max_delay,
                        )
                        import random
                        delay *= (1 + random.uniform(-policy.jitter, policy.jitter))  # nosec B311 - not crypto, retry jitter
                        logger.warning(
                            f"LLM call failed (attempt {attempt + 1}/{policy.max_retries + 1}): "
                            f"{safe_log(str(e))}. Retrying in {delay:.2f}s..."
                        )
                        time.sleep(delay)
                    else:
                        logger.error(
                            f"LLM call failed after {policy.max_retries + 1} attempts: "
                            f"{safe_log(str(last_exception))}"
                        )
            raise last_exception

        import asyncio
        if asyncio.iscoroutinefunction(func):
            return async_wrapper
        return sync_wrapper

    return decorator


# ══════════════════════════════════════════════════════════════════════════════
# TEMPERATURE CLAMPING
# ══════════════════════════════════════════════════════════════════════════════


def clamp_temperature(temperature: float) -> float:
    """Clamp temperature to configured bounds."""
    config = get_guardrail_config()
    return max(config.min_temperature, min(config.max_temperature, temperature))


# ══════════════════════════════════════════════════════════════════════════════
# EXPORTS
# ══════════════════════════════════════════════════════════════════════════════

__all__ = [
    "LLMGuardrailConfig",
    "LLMResponse",
    "RetryPolicy",
    "ValidatedMessage",
    "ValidatedMessages",
    "clamp_temperature",
    "get_guardrail_config",
    "get_retry_policy",
    "redact_all",
    "redact_pii",
    "redact_secrets",
    "reset_guardrail_config",
    "retry_with_backoff",
    "safe_log",
    "validate_messages",
    "validate_response",
]