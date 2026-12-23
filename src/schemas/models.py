"""
Content Engine V1 — Pydantic v2 Schemas

All models use strict validation (extra='forbid') and are designed for
deterministic serialization/deserialization in the LangGraph workflow.
"""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime
from enum import Enum
from typing import Any, Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, computed_field


class Platform(str, Enum):
    """Target publishing platforms."""

    LINKEDIN = "linkedin"
    X = "x"
    # Future: THREADS, MASTODON, BLUESKY


class ContentType(str, Enum):
    """Type of content asset."""

    LINKEDIN_POST = "linkedin_post"
    X_THREAD = "x_thread"
    CAROUSEL = "carousel"
    IMAGE = "image"
    VIDEO_CLIP = "video_clip"


class NodeStatus(str, Enum):
    """Status of a workflow node execution."""

    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    RETRY = "retry"


class TrendBrief(BaseModel):
    """
    A single researched trend item with full provenance.
    Content hash enables deduplication across runs.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    # Core content
    title: str = Field(..., min_length=1, max_length=500)
    summary: str = Field(..., min_length=1, max_length=5000)
    source_url: str = Field(..., pattern=r"^https?://")
    source_platform: Literal[
        "reddit", "hackernews", "arxiv", "youtube", "x", "blog", "other"
    ]

    # Metadata
    author: str | None = Field(None, max_length=200)
    published_at: datetime | None = None
    fetched_at: datetime = Field(default_factory=lambda: datetime.now(UTC))

    # Scoring
    novelty_score: float = Field(..., ge=0.0, le=1.0)
    audience_fit_score: float = Field(..., ge=0.0, le=1.0)
    engagement_signals: dict[str, int] = Field(
        default_factory=dict
    )  # upvotes, comments, views, etc.

    # Deduplication
    content_hash: str = Field(..., pattern=r"^[a-f0-9]{64}$")

    @classmethod
    def create(
        cls,
        title: str,
        summary: str,
        source_url: str,
        source_platform: str,
        author: str | None = None,
        published_at: datetime | None = None,
        engagement_signals: dict[str, int] | None = None,
    ) -> TrendBrief:
        """Factory method that computes content_hash from canonical fields."""
        # Canonical content for hashing: title + summary + source_url
        canonical = f"{title}|{summary}|{source_url}"
        content_hash = hashlib.sha256(canonical.encode("utf-8")).hexdigest()

        return cls(
            title=title,
            summary=summary,
            source_url=source_url,
            source_platform=source_platform,
            author=author,
            published_at=published_at,
            engagement_signals=engagement_signals or {},
            novelty_score=0.5,  # Default, overridden by Supervisor
            audience_fit_score=0.5,  # Default, overridden by Supervisor
            content_hash=content_hash,
        )


class ContentPlan(BaseModel):
    """
    Supervisor's decision: which trend to pursue, angle, and target platforms.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    trend_brief: TrendBrief
    angle: str = Field(..., min_length=10, max_length=2000)  # Editorial angle/hook
    target_platforms: list[Platform] = Field(..., min_length=1)
    key_points: list[str] = Field(..., min_length=1, max_length=10)
    visual_prompt: str | None = Field(None, max_length=1000)  # For media producer
    priority: int = Field(default=1, ge=1, le=10)  # Higher = more important


class DraftAsset(BaseModel):
    """
    A platform-specific content draft ready for critique or publishing.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str = Field(default_factory=lambda: uuid4().hex[:12])
    content_plan_id: str  # Links back to ContentPlan (via trend_brief.content_hash)
    platform: Platform
    content_type: ContentType
    text: str = Field(..., min_length=1)
    media_paths: list[str] = Field(
        default_factory=list
    )  # Local paths to generated visuals
    character_count: int = Field(..., ge=0)
    version: int = Field(default=1, ge=1)  # Incremented on each critique retry
    critique_feedback: str | None = None  # From previous Critic rejection
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))

    @computed_field
    def platform_limit_ok(self) -> bool:
        """Check if text fits platform character limits."""
        limits = {
            Platform.LINKEDIN: 3000,
            Platform.X: 280,  # Per tweet in thread
        }
        limit = limits.get(self.platform, 3000)
        return self.character_count <= limit


class CritiqueResult(BaseModel):
    """
    Critic's structured verdict on a DraftAsset.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    draft_id: str
    passed: bool
    issues: list[str] = Field(default_factory=list)  # Specific, actionable issues
    score_breakdown: dict[str, float] = Field(
        default_factory=dict
    )  # grounding, fluff, length, tone
    retry_count: int = Field(default=0, ge=0, le=2)
    feedback_summary: str = Field(
        ..., min_length=1
    )  # Natural language for Creator retry

    @computed_field
    def should_retry(self) -> bool:
        return not self.passed and self.retry_count < 2


class PublishReceipt(BaseModel):
    """
    Proof of publishing — returned by Publisher node.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str = Field(default_factory=lambda: uuid4().hex[:12])
    draft_id: str
    platform: Platform
    post_id: str  # Platform-native post ID
    post_url: str = Field(..., pattern=r"^(https?|file)://")
    published_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    raw_response: dict[str, Any] = Field(
        default_factory=dict
    )  # Full API response for audit


class VerificationReport(BaseModel):
    """
    Deterministic verification of a live post (no LLM involved).
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    publish_receipt_id: str  # Links to PublishReceipt
    verified: bool
    http_status: int
    content_match: bool  # Published text matches draft (fuzzy)
    screenshot_path: str | None = None
    error_message: str | None = None
    verified_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    latency_ms: int = Field(..., ge=0)


class EngineState(BaseModel):
    """
    LangGraph state — carries all data through the workflow.
    """

    model_config = ConfigDict(extra="forbid")

    # Run metadata
    run_id: str = Field(default_factory=lambda: uuid4().hex[:12])
    started_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    current_node: str = "researcher"
    retry_count: int = 0  # Creator-Critic loop counter
    dry_run: bool = False  # True for dry-run mode (mock LLMs, no external calls)

    # Research phase
    trend_briefs: list[TrendBrief] = Field(default_factory=list)
    selected_trend: TrendBrief | None = None
    source_errors: list[str] = Field(default_factory=list)

    # Planning phase
    content_plan: ContentPlan | None = None

    # Creation phase
    draft_assets: list[DraftAsset] = Field(default_factory=list)
    current_draft: DraftAsset | None = None

    # Critique phase
    critique_result: CritiqueResult | None = None

    # Publishing phase
    publish_receipts: list[PublishReceipt] = Field(default_factory=list)

    # Verification phase
    verification_reports: list[VerificationReport] = Field(default_factory=list)

    # Errors
    errors: list[str] = Field(default_factory=list)

    def to_checkpoint(self) -> dict[str, Any]:
        """Serialize for LangGraph checkpointing."""
        return self.model_dump(mode="json")

    @classmethod
    def from_checkpoint(cls, data: dict[str, Any]) -> EngineState:
        """Deserialize from LangGraph checkpoint."""
        return cls.model_validate(data)
