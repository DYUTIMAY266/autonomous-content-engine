"""
Content Engine V1 — Publisher Node

Dispatches verified drafts (critique_passed == True) through modular publisher adapters:
- LinkedInPublisher (live REST API or local_queue)
- XPublisher (live API v2 or local_queue)

Persists receipts to SQLite and runs post-publish verification.
Dry-run mode is completely side-effect-free (no network calls, no disk writes outside tmp_path).
"""

from __future__ import annotations

import os
import uuid
from datetime import UTC, datetime

from src.publishers import LinkedInPublisher, XPublisher
from src.publishers.base import PublishReceipt as BasePublishReceipt
from src.publishers.base import PublishStatus
from src.schemas.models import DraftAsset, EngineState, Platform, PublishReceipt
from src.storage.db import insert_publish_receipt

# Determine publish mode from environment
PUBLISH_MODE = os.environ.get("PUBLISH_MODE", "local_queue")  # "live" or "local_queue"


async def publisher_node(state: EngineState) -> EngineState:
    """
    Publisher node: publish approved drafts to target platforms.

    Only publishes drafts that passed critique (critique_passed == True).
    Uses modular publisher adapters with mode from PUBLISH_MODE env var.
    In dry-run mode (state.errors contains "DRY_RUN"): uses local_queue mode
    with no side effects (writes to tmp_path in tests, or skips disk writes).
    """
    if not state.draft_assets or not state.content_plan:
        state.errors.append("No drafts or plan to publish")
        state.current_node = "ERROR"
        return state

    # Only publish drafts that passed critique
    if state.critique_result and not state.critique_result.passed:
        if state.critique_result.should_retry:
            state.errors.append("Cannot publish: critique failed and retries remaining")
        else:
            state.errors.append("Cannot publish: critique failed after max retries")
        state.current_node = "ERROR"
        return state

    # Detect dry-run mode
    dry_run = "DRY_RUN" in (state.errors or [])

    # Initialize publishers
    linkedin_publisher = LinkedInPublisher(
        mode=PUBLISH_MODE if not dry_run else "local_queue"
    )
    x_publisher = XPublisher(mode=PUBLISH_MODE if not dry_run else "local_queue")

    receipts = []

    for draft in state.draft_assets:
        # Select publisher based on platform
        if draft.platform == Platform.LINKEDIN:
            publisher = linkedin_publisher
        elif draft.platform == Platform.X:
            publisher = x_publisher
        else:
            state.errors.append(f"No publisher for platform: {draft.platform.value}")
            state.current_node = "ERROR"
            return state

        # Publish
        base_receipt = await publisher.publish(draft)

        # Convert base PublishReceipt to schema PublishReceipt
        receipt = _convert_receipt(base_receipt, draft)
        receipts.append(receipt)

        # Persist to SQLite (skip in dry-run if using tmp_path - handled by test fixtures)
        if not dry_run:
            insert_publish_receipt(receipt)

        # Post-publish verification
        verified = await publisher.verify(base_receipt)
        if not verified:
            # Update receipt with verification failure
            receipt.raw_response["verification"] = "failed"
            if not dry_run:
                # Re-insert with updated raw_response
                insert_publish_receipt(receipt)

    state.publish_receipts = receipts
    state.current_node = "verifier"
    return state


def _convert_receipt(
    base_receipt: BasePublishReceipt, draft: DraftAsset
) -> PublishReceipt:
    """Convert publisher base receipt to schema PublishReceipt."""
    # Map status
    status_map = {
        PublishStatus.PUBLISHED: "published",
        PublishStatus.QUEUED: "queued",
        PublishStatus.FAILED: "failed",
    }

    return PublishReceipt(
        id=base_receipt.receipt_id,
        draft_id=base_receipt.draft_id,
        platform=draft.platform,
        post_id=base_receipt.external_id or f"local_{uuid.uuid4().hex[:12]}",
        post_url=base_receipt.external_url
        or f"https://example.com/local/{base_receipt.receipt_id}",
        published_at=base_receipt.published_at,
        raw_response={
            **base_receipt.raw_response,
            "status": status_map.get(base_receipt.status, "unknown"),
            "draft_version": draft.version,
            "publisher_mode": base_receipt.raw_response.get("mode", "unknown"),
        },
    )


# --- Legacy Mock Publisher (for backward compatibility in tests) ---


async def _mock_publish(draft: DraftAsset) -> PublishReceipt:
    """
    Legacy mock publisher for dry-run mode.
    Kept for backward compatibility with existing tests.
    """
    import asyncio

    await asyncio.sleep(0.1)  # Simulate network latency

    # Generate platform-appropriate fake IDs
    if draft.platform == Platform.LINKEDIN:
        post_id = f"urn:li:share:{uuid.uuid4().hex[:16]}"
        post_url = f"https://www.linkedin.com/feed/update/{post_id}/"
    elif draft.platform == Platform.X:
        post_id = str(uuid.uuid4().int >> 64)  # Twitter-style snowflake-ish
        post_url = f"https://x.com/user/status/{post_id}"
    else:
        post_id = uuid.uuid4().hex[:16]
        post_url = f"https://example.com/post/{post_id}"

    return PublishReceipt(
        id=uuid.uuid4().hex[:12],
        draft_id=draft.id,
        platform=draft.platform,
        post_id=post_id,
        post_url=post_url,
        published_at=datetime.now(UTC),
        raw_response={
            "mock": True,
            "platform": draft.platform.value,
            "status": "published",
            "draft_version": draft.version,
        },
    )


# CLI for standalone testing
if __name__ == "__main__":
    import asyncio

    from src.nodes.creator import creator_node
    from src.nodes.critic import critic_node
    from src.nodes.researcher import researcher_node
    from src.nodes.supervisor import supervisor_node
    from src.storage.db import init_db

    async def main():
        init_db()
        state = EngineState(errors=["DRY_RUN"])
        state = await researcher_node(state)
        state = await supervisor_node(state)
        state = await creator_node(state)
        state = await critic_node(state)
        state = await publisher_node(state)

        print(f"Published {len(state.publish_receipts)} drafts:")
        for receipt in state.publish_receipts:
            print(f"  - {receipt.platform.value}: {receipt.post_url}")
            print(f"    Post ID: {receipt.post_id}")

    asyncio.run(main())
