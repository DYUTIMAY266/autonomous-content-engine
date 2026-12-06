"""
Content Engine V1 — Base Publisher Interface

Abstract BasePublisher class and PublishReceipt model for modular publishing adapters.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import UTC, datetime
from enum import Enum
from typing import Any
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field


class PublishStatus(str, Enum):
    """Status of a publish operation."""

    PUBLISHED = "published"
    QUEUED = "queued"
    FAILED = "failed"


class PublishReceipt(BaseModel):
    """
    Proof of publishing — returned by Publisher adapters.
    Compatible with existing src.schemas.models.PublishReceipt.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    receipt_id: str = Field(default_factory=lambda: uuid4().hex[:12])
    draft_id: str
    platform: str
    status: PublishStatus
    external_id: str | None = None  # Platform-native post ID
    external_url: str | None = None  # URL to the published post
    published_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    error: str | None = None
    raw_response: dict[str, Any] = Field(default_factory=dict)

    # Compatibility property for existing code
    @property
    def id(self) -> str:
        return self.receipt_id

    @property
    def post_id(self) -> str:
        return self.external_id or ""

    @property
    def post_url(self) -> str:
        return self.external_url or ""

    @property
    def platform_enum(self):
        from src.schemas.models import Platform

        return Platform(self.platform)


class BasePublisher(ABC):
    """
    Abstract base class for platform publishers.

    Implementations must provide:
    - publish(draft): Publish a draft and return a PublishReceipt
    - verify(receipt): Verify a published post is live and matches the draft
    """

    def __init__(self, mode: str = "local_queue"):
        """
        Initialize publisher.

        Args:
            mode: "live" for real API calls, "local_queue" for safe fallback
        """
        self.mode = mode

    @abstractmethod
    async def publish(self, draft: Any) -> PublishReceipt:
        """
        Publish a draft to the platform.

        Args:
            draft: DraftAsset with text, platform, content_type, etc.

        Returns:
            PublishReceipt with status, external_id, external_url
        """

    @abstractmethod
    async def verify(self, receipt: PublishReceipt) -> bool:
        """
        Verify a published post is live and content matches.

        Args:
            receipt: PublishReceipt from a previous publish call

        Returns:
            True if verified, False otherwise
        """

    def _build_receipt(
        self,
        draft_id: str,
        platform: str,
        status: PublishStatus,
        external_id: str | None = None,
        external_url: str | None = None,
        error: str | None = None,
        raw_response: dict[str, Any] | None = None,
    ) -> PublishReceipt:
        """Helper to build a PublishReceipt."""
        return PublishReceipt(
            draft_id=draft_id,
            platform=platform,
            status=status,
            external_id=external_id,
            external_url=external_url,
            error=error,
            raw_response=raw_response or {},
        )
