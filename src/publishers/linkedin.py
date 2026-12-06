"""
Content Engine V1 — LinkedIn Publisher Adapter

Supports:
- mode="live": Posts to LinkedIn REST API /rest/posts (requires LINKEDIN_ACCESS_TOKEN, LINKEDIN_AUTHOR_URN)
- mode="local_queue": Default safe fallback, writes ready-to-post payloads to outbox/linkedin_<draft_id>.json
"""

from __future__ import annotations

import json
import os
from datetime import UTC, datetime
from pathlib import Path

import httpx

from src.publishers.base import BasePublisher, PublishReceipt, PublishStatus
from src.schemas.models import DraftAsset


class LinkedInPublisher(BasePublisher):
    """
    LinkedIn publisher using REST API.

    Live mode requires:
    - LINKEDIN_ACCESS_TOKEN: OAuth 2.0 access token with w_member_social scope
    - LINKEDIN_AUTHOR_URN: Author URN (e.g., "urn:li:person:XXXXXX" or "urn:li:organization:XXXXXX")

    Local queue mode writes JSON payloads to outbox/ for manual review.
    """

    BASE_URL = "https://api.linkedin.com/rest"

    def __init__(
        self,
        mode: str = "local_queue",
        access_token: str | None = None,
        author_urn: str | None = None,
        outbox_dir: Path | None = None,
    ):
        super().__init__(mode)
        self.access_token = access_token or os.environ.get("LINKEDIN_ACCESS_TOKEN")
        self.author_urn = author_urn or os.environ.get("LINKEDIN_AUTHOR_URN")
        self.outbox_dir = outbox_dir or Path("outbox")
        self.outbox_dir.mkdir(parents=True, exist_ok=True)

    def _resolve_mode(self) -> str:
        """Resolve effective mode at publish time (allows credential injection)."""
        if self.mode == "live" and (not self.access_token or not self.author_urn):
            return "local_queue"
        return self.mode

    async def publish(self, draft: DraftAsset) -> PublishReceipt:
        """
        Publish a LinkedIn post.

        In live mode: POST to /rest/posts
        In local_queue mode: Write JSON to outbox/
        """
        effective_mode = self._resolve_mode()
        if effective_mode == "live":
            return await self._publish_live(draft)
        else:
            return await self._publish_local_queue(draft)

    async def _publish_live(self, draft: DraftAsset) -> PublishReceipt:
        """Publish to LinkedIn REST API."""
        if not self.access_token or not self.author_urn:
            return self._build_receipt(
                draft_id=draft.id,
                platform=draft.platform.value,
                status=PublishStatus.FAILED,
                error="Missing LINKEDIN_ACCESS_TOKEN or LINKEDIN_AUTHOR_URN",
            )

        # Build LinkedIn post payload
        # LinkedIn UGC Posts API format
        payload = {
            "author": self.author_urn,
            "commentary": draft.text,
            "visibility": "PUBLIC",
            "distribution": {
                "feedDistribution": "MAIN_FEED",
                "targetEntities": [],
                "thirdPartyDistributionChannels": [],
            },
            "lifecycleState": "PUBLISHED",
        }

        # Add media if present (simplified - real impl would upload first)
        if draft.media_paths:
            # For now, skip media in live mode (would need upload registration)
            pass

        headers = {
            "Authorization": f"Bearer {self.access_token}",
            "Content-Type": "application/json",
            "LinkedIn-Version": "2024-01",  # API version
            "X-Restli-Protocol-Version": "2.0.0",
        }

        try:
            async with httpx.AsyncClient(timeout=30.0) as client:
                resp = await client.post(
                    f"{self.BASE_URL}/posts",
                    json=payload,
                    headers=headers,
                )

                if resp.status_code in (200, 201):
                    data = resp.json()
                    # LinkedIn returns post URN in various formats
                    post_urn = data.get("id") or data.get("urn") or data.get("post_urn")
                    post_url = (
                        f"https://www.linkedin.com/feed/update/{post_urn}/"
                        if post_urn
                        else None
                    )

                    return self._build_receipt(
                        draft_id=draft.id,
                        platform=draft.platform.value,
                        status=PublishStatus.PUBLISHED,
                        external_id=post_urn,
                        external_url=post_url,
                        raw_response=data,
                    )
                elif resp.status_code == 401:
                    return self._build_receipt(
                        draft_id=draft.id,
                        platform=draft.platform.value,
                        status=PublishStatus.FAILED,
                        error=f"LinkedIn auth failed (401): {resp.text}",
                        raw_response={"status_code": 401, "response": resp.text},
                    )
                elif resp.status_code == 429:
                    return self._build_receipt(
                        draft_id=draft.id,
                        platform=draft.platform.value,
                        status=PublishStatus.FAILED,
                        error=f"LinkedIn rate limited (429): {resp.text}",
                        raw_response={"status_code": 429, "response": resp.text},
                    )
                else:
                    return self._build_receipt(
                        draft_id=draft.id,
                        platform=draft.platform.value,
                        status=PublishStatus.FAILED,
                        error=f"LinkedIn API error ({resp.status_code}): {resp.text}",
                        raw_response={
                            "status_code": resp.status_code,
                            "response": resp.text,
                        },
                    )

        except httpx.TimeoutException:
            return self._build_receipt(
                draft_id=draft.id,
                platform=draft.platform.value,
                status=PublishStatus.FAILED,
                error="LinkedIn API timeout",
            )
        except httpx.RequestError as e:
            return self._build_receipt(
                draft_id=draft.id,
                platform=draft.platform.value,
                status=PublishStatus.FAILED,
                error=f"LinkedIn request error: {e}",
            )

    async def _publish_local_queue(self, draft: DraftAsset) -> PublishReceipt:
        """Write ready-to-post payload to outbox directory."""
        # Build the payload that would be sent to LinkedIn
        payload = {
            "author": self.author_urn or "urn:li:person:PLACEHOLDER",
            "commentary": draft.text,
            "visibility": "PUBLIC",
            "distribution": {
                "feedDistribution": "MAIN_FEED",
                "targetEntities": [],
                "thirdPartyDistributionChannels": [],
            },
            "lifecycleState": "PUBLISHED",
        }

        # Write to outbox
        filename = f"linkedin_{draft.id}.json"
        filepath = self.outbox_dir / filename

        outbox_data = {
            "draft_id": draft.id,
            "platform": draft.platform.value,
            "content_type": draft.content_type.value,
            "version": draft.version,
            "payload": payload,
            "text": draft.text,
            "character_count": draft.character_count,
            "media_paths": draft.media_paths,
            "queued_at": datetime.now(UTC).isoformat(),
            "mode": "local_queue",
        }

        filepath.write_text(json.dumps(outbox_data, indent=2), encoding="utf-8")

        # Return a queued receipt
        return self._build_receipt(
            draft_id=draft.id,
            platform=draft.platform.value,
            status=PublishStatus.QUEUED,
            external_id=f"queued:{filename}",
            external_url=f"file://{filepath.absolute()}",
            raw_response={"outbox_file": str(filepath), "mode": "local_queue"},
        )

    async def verify(self, receipt: PublishReceipt) -> bool:
        """
        Verify a LinkedIn post is live.

        In live mode: HTTP GET to post URL, check 200 status
        In local_queue mode: Check file exists in outbox
        """
        if self.mode == "live":
            return await self._verify_live(receipt)
        else:
            return await self._verify_local_queue(receipt)

    async def _verify_live(self, receipt: PublishReceipt) -> bool:
        """Verify live LinkedIn post via HTTP."""
        if not receipt.external_url:
            return False

        try:
            async with httpx.AsyncClient(timeout=10.0, follow_redirects=True) as client:
                resp = await client.get(receipt.external_url)
                return resp.status_code == 200
        except (httpx.RequestError, httpx.TimeoutException):
            return False

    async def _verify_local_queue(self, receipt: PublishReceipt) -> bool:
        """Verify local queue file exists."""
        if not receipt.external_id or not receipt.external_id.startswith("queued:"):
            return False

        filename = receipt.external_id.replace("queued:", "")
        filepath = self.outbox_dir / filename
        return filepath.exists()


# Convenience function for direct use
async def publish_linkedin(
    draft: DraftAsset, mode: str = "local_queue"
) -> PublishReceipt:
    """Convenience function to publish a LinkedIn draft."""
    publisher = LinkedInPublisher(mode=mode)
    return await publisher.publish(draft)


async def verify_linkedin(receipt: PublishReceipt, mode: str = "local_queue") -> bool:
    """Convenience function to verify a LinkedIn receipt."""
    publisher = LinkedInPublisher(mode=mode)
    return await publisher.verify(receipt)
