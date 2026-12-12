"""
Content Engine V1 — LLM Guardrails Unit Tests

Tests cover:
- Configuration loading from environment
- Input validation (length, format)
- Output validation (token bounds)
- PII/secret redaction
- Retry policy and exponential backoff
- Temperature clamping

All tests use synthetic tokens only — no real API keys.
"""

from __future__ import annotations

import asyncio
import os
from unittest.mock import patch

import pytest

from src.core.llm_guardrails import (
    LLMGuardrailConfig,
    RetryPolicy,
    ValidatedMessage,
    clamp_temperature,
    get_guardrail_config,
    get_retry_policy,
    redact_all,
    redact_pii,
    redact_secrets,
    reset_guardrail_config,
    retry_with_backoff,
    safe_log,
    validate_messages,
    validate_response,
)

# ══════════════════════════════════════════════════════════════════════════════
# FIXTURES
# ══════════════════════════════════════════════════════════════════════════════


@pytest.fixture(autouse=True)
def reset_config():
    """Reset global config before each test."""
    reset_guardrail_config()
    yield
    reset_guardrail_config()


@pytest.fixture
def mock_env():
    """Mock environment variables for testing."""
    with patch.dict(
        os.environ,
        {
            "LLM_BASE_URL": "https://api.test.example/v1",
            "LLM_API_KEY": "sk-test-mock-0000",
            "FAST_MODEL": "test/fast-model",
            "REASON_MODEL": "test/reason-model",
            "MAX_INPUT_CHARS": "50000",
            "MAX_OUTPUT_TOKENS": "4096",
            "LLM_MAX_RETRIES": "3",
            "LLM_RETRY_BASE_DELAY": "0.5",
            "LLM_RETRY_MAX_DELAY": "10.0",
            "ENABLE_PII_REDACTION": "true",
            "ENABLE_SECRET_REDACTION": "true",
            "MIN_TEMPERATURE": "0.0",
            "MAX_TEMPERATURE": "0.7",
        },
        clear=True,
    ):
        yield


# ══════════════════════════════════════════════════════════════════════════════
# CONFIGURATION TESTS
# ══════════════════════════════════════════════════════════════════════════════


class TestLLMGuardrailConfig:
    """Tests for LLMGuardrailConfig loading and validation."""

    def test_defaults(self):
        """Test default configuration values."""
        config = LLMGuardrailConfig()
        assert config.llm_base_url == "http://127.0.0.1:4000/v1"
        assert config.fast_model == "groq/llama-3.3-70b-versatile"
        assert config.reason_model == "nvidia/nemotron-3-ultra-550b-a55b"
        assert config.max_input_chars == 100_000
        assert config.max_output_tokens == 8192
        assert config.llm_max_retries == 2

    def test_from_env(self, mock_env):
        """Test loading configuration from environment."""
        config = LLMGuardrailConfig.from_env()
        assert config.llm_base_url == "https://api.test.example/v1"
        assert config.llm_api_key == "sk-test-mock-0000"
        assert config.fast_model == "test/fast-model"
        assert config.reason_model == "test/reason-model"
        assert config.max_input_chars == 50_000
        assert config.max_output_tokens == 4096
        assert config.llm_max_retries == 3
        assert config.llm_retry_base_delay == 0.5
        assert config.llm_retry_max_delay == 10.0
        assert config.enable_pii_redaction is True
        assert config.enable_secret_redaction is True
        assert config.min_temperature == 0.0
        assert config.max_temperature == 0.7

    def test_invalid_base_url(self):
        """Test that invalid base URL raises validation error."""
        with pytest.raises(Exception) as exc_info:
            LLMGuardrailConfig(llm_base_url="invalid-url")
        assert "invalid_base_url" in str(exc_info.value)

    def test_empty_model_alias(self):
        """Test that empty model alias raises validation error."""
        with pytest.raises(Exception) as exc_info:
            LLMGuardrailConfig(fast_model="")
        assert "empty_model_alias" in str(exc_info.value)

    def test_temperature_bounds_validation(self):
        """Test that min_temperature > max_temperature raises error."""
        with pytest.raises(Exception) as exc_info:
            LLMGuardrailConfig(min_temperature=1.0, max_temperature=0.5)
        assert "invalid_temperature_bounds" in str(exc_info.value)

    def test_global_config_singleton(self, mock_env):
        """Test that get_guardrail_config returns singleton."""
        config1 = get_guardrail_config()
        config2 = get_guardrail_config()
        assert config1 is config2

    def test_reset_config(self, mock_env):
        """Test that reset_guardrail_config clears singleton."""
        config1 = get_guardrail_config()
        reset_guardrail_config()
        config2 = get_guardrail_config()
        assert config1 is not config2


# ══════════════════════════════════════════════════════════════════════════════
# INPUT VALIDATION TESTS
# ══════════════════════════════════════════════════════════════════════════════


class TestInputValidation:
    """Tests for message input validation."""

    def test_valid_message(self):
        """Test valid message passes validation."""
        msg = ValidatedMessage(role="user", content="Hello, world!")
        assert msg.role == "user"
        assert msg.content == "Hello, world!"

    def test_valid_messages_list(self):
        """Test valid messages list passes validation."""
        messages = [
            {"role": "system", "content": "You are helpful."},
            {"role": "user", "content": "Hello!"},
        ]
        validated = validate_messages(messages)
        assert len(validated.messages) == 2

    def test_message_too_long(self):
        """Test that message exceeding max_input_chars fails."""
        config = get_guardrail_config()
        long_content = "x" * (config.max_input_chars + 1)
        with pytest.raises(Exception) as exc_info:
            ValidatedMessage(role="user", content=long_content)
        assert "input_too_long" in str(exc_info.value)

    def test_total_input_too_long(self, mock_env):
        """Test that total input exceeding max_input_chars fails."""
        config = get_guardrail_config()
        # Create messages that together exceed the limit
        long_content = "x" * (config.max_input_chars // 2 + 1)
        messages = [
            {"role": "user", "content": long_content},
            {"role": "user", "content": long_content},
        ]
        with pytest.raises(Exception) as exc_info:
            validate_messages(messages)
        assert "total_input_too_long" in str(exc_info.value)

    def test_invalid_role(self):
        """Test that invalid role fails validation."""
        from pydantic import ValidationError
        with pytest.raises(ValidationError):
            ValidatedMessage(role="invalid", content="test")

    def test_empty_content(self):
        """Test that empty content fails validation."""
        from pydantic import ValidationError
        with pytest.raises(ValidationError):
            ValidatedMessage(role="user", content="")


# ══════════════════════════════════════════════════════════════════════════════
# OUTPUT VALIDATION TESTS
# ══════════════════════════════════════════════════════════════════════════════


class TestOutputValidation:
    """Tests for LLM response validation."""

    def test_valid_response(self):
        """Test valid response passes validation."""
        response = {
            "content": "Valid response content",
            "usage": {"prompt_tokens": 10, "completion_tokens": 20, "total_tokens": 30},
            "model": "test-model",
            "finish_reason": "stop",
        }
        validated = validate_response(response)
        assert validated.content == "Valid response content"

    def test_response_too_long(self, mock_env):
        """Test that response exceeding max_output_tokens fails."""
        config = get_guardrail_config()
        # Create content that would exceed token limit (~4 chars per token)
        long_content = "x" * (config.max_output_tokens * 4 + 100)
        response = {"content": long_content}
        with pytest.raises(Exception) as exc_info:
            validate_response(response)
        assert "output_too_long" in str(exc_info.value)

    def test_response_without_usage(self):
        """Test response without usage field passes."""
        response = {"content": "Short response"}
        validated = validate_response(response)
        assert validated.usage is None


# ══════════════════════════════════════════════════════════════════════════════
# PII/SECRET REDACTION TESTS
# ══════════════════════════════════════════════════════════════════════════════


class TestRedaction:
    """Tests for PII and secret redaction."""

    def test_redact_openai_key(self):
        """Test OpenAI API key redaction."""
        text = "My key is sk-abcdefghijklmnopqrstuvwxyz123456"
        result = redact_secrets(text)
        assert "sk-***" in result
        assert "abcdefghijklmnopqrstuvwxyz123456" not in result

    def test_redact_anthropic_key(self):
        """Test Anthropic API key redaction."""
        text = "Key: sk-ant-abcdefghijklmnopqrstuvwxyz1234567890123456789012345678901234"
        result = redact_secrets(text)
        assert "sk-ant-***" in result
        # Should not be caught by generic OpenAI pattern
        assert result == "Key: sk-ant-***"

    def test_redact_github_token(self):
        """Test GitHub token redaction."""
        text = "Token: ghp_abcdefghijklmnopqrstuvwxyz123456"
        result = redact_secrets(text)
        assert "gh_**" in result

    def test_redact_bearer_token(self):
        """Test Bearer token redaction."""
        text = "Authorization: Bearer abcdefghijklmnopqrstuvwxyz"
        result = redact_secrets(text)
        assert "Bearer ***" in result

    def test_redact_email(self):
        """Test email redaction."""
        text = "Contact me at user@example.com"
        result = redact_pii(text)
        assert "[EMAIL]" in result
        assert "user@example.com" not in result

    def test_redact_phone(self):
        """Test phone number redaction."""
        text = "Call me at +1-555-123-4567"
        result = redact_pii(text)
        assert "[PHONE]" in result

    def test_redact_credit_card(self):
        """Test credit card redaction."""
        text = "Card: 1234-5678-9012-3456"
        result = redact_pii(text)
        assert "[CARD]" in result

    def test_redact_ssn(self):
        """Test SSN redaction."""
        text = "SSN: 123-45-6789"
        result = redact_pii(text)
        assert "[SSN]" in result

    def test_redact_ip(self):
        """Test IP address redaction."""
        text = "Server at 192.168.1.1"
        result = redact_pii(text)
        assert "[IP]" in result

    def test_redact_all_combined(self):
        """Test combined redaction."""
        text = "API key: sk-abcdefghijklmnop, email: user@test.com, phone: 555-123-4567"
        result = redact_all(text)
        assert "sk-***" in result
        assert "[EMAIL]" in result
        assert "[PHONE]" in result

    def test_safe_log_truncation(self):
        """Test safe_log truncates long content."""
        long_text = "x" * 1000
        result = safe_log(long_text, max_chars=100)
        assert len(result) <= 114  # 100 + len("...[truncated]") = 114
        assert result.endswith("[truncated]")

    def test_safe_log_redacts_secrets(self):
        """Test safe_log redacts secrets."""
        text = "Key: sk-abcdefghijklmnopqrstuvwxyz123456"
        result = safe_log(text)
        assert "sk-***" in result


# ══════════════════════════════════════════════════════════════════════════════
# RETRY POLICY TESTS
# ══════════════════════════════════════════════════════════════════════════════


class TestRetryPolicy:
    """Tests for retry policy and exponential backoff."""

    def test_default_retry_policy(self):
        """Test default retry policy values."""
        policy = get_retry_policy()
        assert policy.max_retries == 2
        assert policy.base_delay == 1.0
        assert policy.max_delay == 30.0

    def test_retry_policy_from_env(self, mock_env):
        """Test retry policy loaded from environment."""
        policy = get_retry_policy()
        assert policy.max_retries == 3
        assert policy.base_delay == 0.5
        assert policy.max_delay == 10.0

    @pytest.mark.asyncio
    async def test_retry_with_backoff_async_success(self):
        """Test async retry decorator succeeds on first try."""
        call_count = 0

        @retry_with_backoff(RetryPolicy(max_retries=3, base_delay=0.01))
        async def successful_call():
            nonlocal call_count
            call_count += 1
            return "success"

        result = await successful_call()
        assert result == "success"
        assert call_count == 1

    @pytest.mark.asyncio
    async def test_retry_with_backoff_async_retries(self):
        """Test async retry decorator retries on failure."""
        call_count = 0

        @retry_with_backoff(RetryPolicy(max_retries=3, base_delay=0.01))
        async def failing_call():
            nonlocal call_count
            call_count += 1
            if call_count < 3:
                raise ValueError("Temporary failure")
            return "success"

        result = await failing_call()
        assert result == "success"
        assert call_count == 3

    @pytest.mark.asyncio
    async def test_retry_with_backoff_async_exhausted(self):
        """Test async retry decorator raises after max retries."""
        call_count = 0

        @retry_with_backoff(RetryPolicy(max_retries=2, base_delay=0.01))
        async def always_fails():
            nonlocal call_count
            call_count += 1
            raise ValueError("Permanent failure")

        with pytest.raises(ValueError, match="Permanent failure"):
            await always_fails()
        assert call_count == 3  # initial + 2 retries

    def test_retry_with_backoff_sync(self):
        """Test sync retry decorator."""
        call_count = 0

        @retry_with_backoff(RetryPolicy(max_retries=2, base_delay=0.01))
        def sync_failing_call():
            nonlocal call_count
            call_count += 1
            if call_count < 2:
                raise ValueError("Temporary failure")
            return "success"

        result = sync_failing_call()
        assert result == "success"
        assert call_count == 2


# ══════════════════════════════════════════════════════════════════════════════
# TEMPERATURE CLAMPING TESTS
# ══════════════════════════════════════════════════════════════════════════════


class TestTemperatureClamping:
    """Tests for temperature clamping."""

    def test_clamp_within_bounds(self):
        """Test temperature within bounds passes through."""
        assert clamp_temperature(0.5) == 0.5
        assert clamp_temperature(0.0) == 0.0
        assert clamp_temperature(1.0) == 1.0

    def test_clamp_below_min(self, mock_env):
        """Test temperature below min gets clamped."""
        assert clamp_temperature(-0.5) == 0.0

    def test_clamp_above_max(self, mock_env):
        """Test temperature above max gets clamped."""
        assert clamp_temperature(1.5) == 0.7  # MAX_TEMPERATURE=0.7 in mock_env

    def test_clamp_default_bounds(self):
        """Test clamping with default bounds (0.0-1.0)."""
        reset_guardrail_config()  # Use defaults
        assert clamp_temperature(1.5) == 1.0
        assert clamp_temperature(-0.5) == 0.0


# ══════════════════════════════════════════════════════════════════════════════
# INTEGRATION TESTS
# ══════════════════════════════════════════════════════════════════════════════


class TestIntegration:
    """Integration tests for guardrails working together."""

    def test_full_validation_pipeline(self, mock_env):
        """Test full validation pipeline: input -> output -> redaction."""
        # Validate input
        messages = [
            {"role": "system", "content": "You are a helpful assistant."},
            {"role": "user", "content": "My API key is sk-test-mock-0000123456, email me at test@example.com"},
        ]
        validated_input = validate_messages(messages)
        assert len(validated_input.messages) == 2

        # Simulate response with secret
        response = {
            "content": "Here is your key: sk-test-mock-0000123456 and email test@example.com",
            "usage": {"prompt_tokens": 50, "completion_tokens": 100, "total_tokens": 150},
        }
        validated_output = validate_response(response)
        assert "sk-test-mock-0000123456" in validated_output.content

        # Redact for logging
        log_output = safe_log(validated_output.content)
        assert "sk-***" in log_output
        assert "[EMAIL]" in log_output

    def test_retry_with_validation(self, mock_env):
        """Test retry decorator with validation."""
        attempt = 0

        @retry_with_backoff(RetryPolicy(max_retries=2, base_delay=0.01))
        async def validated_call(messages: list[dict]) -> str:
            nonlocal attempt
            attempt += 1
            # Validate input each attempt
            validate_messages(messages)
            if attempt < 2:
                raise ConnectionError("Network error")
            return "success"

        messages = [{"role": "user", "content": "test"}]
        result = asyncio.run(validated_call(messages))
        assert result == "success"
        assert attempt == 2