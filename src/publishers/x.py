"""
Content Engine V1 — X (Twitter) Publisher Adapter

Supports:
- mode="live": Posts single post or sequential thread via X API v2 POST /2/tweets
  with reply.in_reply_to_tweet_id for threading (requires X API credentials)
- mode="local_queue": Default safe fallback, writes structured thread payloads
  to outbox/x_<draft_id>.json
"""

from __future__ import annotations

import json
import os
from datetime import UTC, datetime
from pathlib import Path

import httpx

from src.publishers.base import BasePublisher, PublishReceipt, PublishStatus
from src.schemas.models import DraftAsset


class XPublisher(BasePublisher):
    """
    X (Twitter) publisher using API v2.

    Live mode requires (set in .env or environment):
    - X_API_KEY: Consumer API Key
    - X_API_SECRET: Consumer API Secret
    - X_ACCESS_TOKEN: Access Token
    - X_ACCESS_SECRET: Access Token Secret
    - X_BEARER_TOKEN: Bearer Token (OAuth 2.0)

    Uses OAuth 1.0a for posting tweets (requires Elevated/Enterprise access for write).
    For threading: Uses reply.in_reply_to_tweet_id on subsequent tweets.

    Local queue mode writes JSON payloads to outbox/ for manual review.
    """

    BASE_URL = "https://api.twitter.com/2"

    def __init__(
        self,
        mode: str = "local_queue",
        api_key: str | None = None,
        api_secret: str | None = None,
        access_token: str | None = None,
        access_secret: str | None = None,
        bearer_token: str | None = None,
        outbox_dir: Path | None = None,
    ):
        super().__init__(mode)
        self.api_key = api_key or os.environ.get("X_API_KEY")
        self.api_secret = api_secret or os.environ.get("X_API_SECRET")
        self.access_token = access_token or os.environ.get("X_ACCESS_TOKEN")
        self.access_secret = access_secret or os.environ.get("X_ACCESS_SECRET")
        self.bearer_token = bearer_token or os.environ.get("X_BEARER_TOKEN")
        self.outbox_dir = outbox_dir or Path("outbox")
        self.outbox_dir.mkdir(parents=True, exist_ok=True)

    def _has_credentials(self) -> bool:
        """Check if we have minimum credentials for live posting."""
        # Need at least bearer token for OAuth 2.0, or all OAuth 1.0a credentials
        return bool(self.bearer_token) or all(
            [self.api_key, self.api_secret, self.access_token, self.access_secret]
        )

    def _resolve_mode(self) -> str:
        """Resolve effective mode at publish time (allows credential injection)."""
        if self.mode == "live" and not self._has_credentials():
            return "local_queue"
        return self.mode

    def _get_oauth1_auth(self) -> httpx.Auth | None:
        """Get OAuth 1.0a auth for requests."""
        if not all(
            [self.api_key, self.api_secret, self.access_token, self.access_secret]
        ):
            return None
        from requests_oauthlib import OAuth1

        return OAuth1(
            self.api_key,
            client_secret=self.api_secret,
            resource_owner_key=self.access_token,
            resource_owner_secret=self.access_secret,
        )

    def _get_bearer_headers(self) -> dict[str, str]:
        """Get headers for Bearer token auth."""
        if not self.bearer_token:
            return {}
        return {
            "Authorization": f"Bearer {self.bearer_token}",
            "Content-Type": "application/json",
        }

    async def publish(self, draft: DraftAsset) -> PublishReceipt:
        """
        Publish an X thread.

        In live mode: POST to /2/tweets with threading
        In local_queue mode: Write JSON to outbox/
        """
        effective_mode = self._resolve_mode()
        if effective_mode == "live":
            return await self._publish_live(draft)
        else:
            return await self._publish_local_queue(draft)

    def _split_thread(self, text: str) -> list[str]:
        """Split X thread text into individual tweets."""
        # Expected format: "1/5 First tweet\n\n2/5 Second tweet\n\n..."
        import re

        tweets = re.split(r"\n\s*\d+/\d+\s*", text)
        tweets = [t.strip() for t in tweets if t.strip()]

        # If no thread markers found, treat as single tweet
        if len(tweets) <= 1:
            return [text.strip()]

        return tweets

    async def _publish_live(self, draft: DraftAsset) -> PublishReceipt:
        """Publish X thread via API v2."""
        if not self._has_credentials():
            return self._build_receipt(
                draft_id=draft.id,
                platform=draft.platform.value,
                status=PublishStatus.FAILED,
                error="Missing X API credentials",
            )

        tweets = self._split_thread(draft.text)
        if not tweets:
            return self._build_receipt(
                draft_id=draft.id,
                platform=draft.platform.value,
                status=PublishStatus.FAILED,
                error="No tweet content to publish",
            )

        tweet_ids = []
        tweet_urls = []
        last_tweet_id = None

        # Use Bearer token auth (OAuth 2.0) if available, else OAuth 1.0a
        use_bearer = bool(self.bearer_token)
        headers = (
            self._get_bearer_headers()
            if use_bearer
            else {"Content-Type": "application/json"}
        )
        auth = None if use_bearer else self._get_oauth1_auth()

        try:
            async with httpx.AsyncClient(timeout=30.0, auth=auth) as client:
                for i, tweet_text in enumerate(tweets):
                    payload = {"text": tweet_text}

                    # For threaded replies, add reply reference
                    if last_tweet_id and i > 0:
                        payload["reply"] = {"in_reply_to_tweet_id": last_tweet_id}

                    resp = await client.post(
                        f"{self.BASE_URL}/tweets",
                        json=payload,
                        headers=headers,
                    )

                    if resp.status_code in (200, 201):
                        data = resp.json()
                        tweet_data = data.get("data", {})
                        tweet_id = tweet_data.get("id")
                        if tweet_id:
                            tweet_ids.append(tweet_id)
                            tweet_urls.append(f"https://x.com/user/status/{tweet_id}")
                            last_tweet_id = tweet_id
                        else:
                            # Partial success - some tweets posted
                            return self._build_receipt(
                                draft_id=draft.id,
                                platform=draft.platform.value,
                                status=PublishStatus.FAILED,
                                error=f"Tweet {i + 1} posted but no ID returned",
                                raw_response={"tweet_ids": tweet_ids, "partial": True},
                            )
                    elif resp.status_code == 401:
                        return self._build_receipt(
                            draft_id=draft.id,
                            platform=draft.platform.value,
                            status=PublishStatus.FAILED,
                            error=f"X auth failed (401): {resp.text}",
                            raw_response={
                                "status_code": 401,
                                "response": resp.text,
                                "tweet_ids": tweet_ids,
                                "partial": bool(tweet_ids),
                            },
                        )
                    elif resp.status_code == 429:
                        return self._build_receipt(
                            draft_id=draft.id,
                            platform=draft.platform.value,
                            status=PublishStatus.FAILED,
                            error=f"X rate limited (429): {resp.text}",
                            raw_response={
                                "status_code": 429,
                                "response": resp.text,
                                "tweet_ids": tweet_ids,
                                "partial": bool(tweet_ids),
                            },
                        )
                    else:
                        return self._build_receipt(
                            draft_id=draft.id,
                            platform=draft.platform.value,
                            status=PublishStatus.FAILED,
                            error=f"X API error ({resp.status_code}) on tweet {i + 1}: {resp.text}",
                            raw_response={
                                "status_code": resp.status_code,
                                "response": resp.text,
                                "tweet_ids": tweet_ids,
                                "partial": bool(tweet_ids),
                            },
                        )

            # All tweets posted successfully
            return self._build_receipt(
                draft_id=draft.id,
                platform=draft.platform.value,
                status=PublishStatus.PUBLISHED,
                external_id=tweet_ids[0] if tweet_ids else None,  # First tweet ID
                external_url=tweet_urls[0] if tweet_urls else None,  # First tweet URL
                raw_response={
                    "tweet_ids": tweet_ids,
                    "tweet_urls": tweet_urls,
                    "thread_length": len(tweets),
                },
            )

        except httpx.TimeoutException:
            return self._build_receipt(
                draft_id=draft.id,
                platform=draft.platform.value,
                status=PublishStatus.FAILED,
                error="X API timeout",
                raw_response={"tweet_ids": tweet_ids},
            )
        except httpx.RequestError as e:
            return self._build_receipt(
                draft_id=draft.id,
                platform=draft.platform.value,
                status=PublishStatus.FAILED,
                error=f"X request error: {e}",
                raw_response={"tweet_ids": tweet_ids},
            )

    async def _publish_local_queue(self, draft: DraftAsset) -> PublishReceipt:
        """Write structured thread payload to outbox directory."""
        tweets = self._split_thread(draft.text)

        thread_payload = {
            "draft_id": draft.id,
            "platform": draft.platform.value,
            "content_type": draft.content_type.value,
            "version": draft.version,
            "tweets": [
                {"index": i, "text": tweet, "character_count": len(tweet)}
                for i, tweet in enumerate(tweets)
            ],
            "total_tweets": len(tweets),
            "total_characters": sum(len(t) for t in tweets),
            "queued_at": datetime.now(UTC).isoformat(),
            "mode": "local_queue",
        }

        # Write to outbox
        filename = f"x_{draft.id}.json"
        filepath = self.outbox_dir / filename
        filepath.write_text(json.dumps(thread_payload, indent=2), encoding="utf-8")

        # Return a queued receipt
        return self._build_receipt(
            draft_id=draft.id,
            platform=draft.platform.value,
            status=PublishStatus.QUEUED,
            external_id=f"queued:{filename}",
            external_url=f"file://{filepath.absolute()}",
            raw_response={
                "outbox_file": str(filepath),
                "mode": "local_queue",
                "tweet_count": len(tweets),
            },
        )

    async def verify(self, receipt: PublishReceipt) -> bool:
        """
        Verify an X post/thread is live.

        In live mode: HTTP GET to first tweet URL, check 200 status
        In local_queue mode: Check file exists in outbox
        """
        if self.mode == "live":
            return await self._verify_live(receipt)
        else:
            return await self._verify_local_queue(receipt)

    async def _verify_live(self, receipt: PublishReceipt) -> bool:
        """Verify live X post via HTTP."""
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


# Convenience functions for direct use
async def publish_x(draft: DraftAsset, mode: str = "local_queue") -> PublishReceipt:
    """Convenience function to publish an X draft."""
    publisher = XPublisher(mode=mode)
    return await publisher.publish(draft)


async def verify_x(receipt: PublishReceipt, mode: str = "local_queue") -> bool:
    """Convenience function to verify an X receipt."""
    publisher = XPublisher(mode=mode)
    return await publisher.verify(receipt)
