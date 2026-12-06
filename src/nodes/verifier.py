"""
Content Engine V1 — Verifier Node

Deterministic verification of live posts (NO LLM).
Waits 15s post-publish, checks HTTP status, content match, captures screenshot.
Logs VerificationReport to SQLite.
"""

from __future__ import annotations

import asyncio
import time
from datetime import UTC, datetime
from urllib.parse import urlparse

import httpx

from src.schemas.models import EngineState, PublishReceipt, VerificationReport
from src.storage.db import insert_verification_report

VERIFICATION_DELAY_SECONDS = 15
HTTP_TIMEOUT_SECONDS = 10
CONTENT_MATCH_THRESHOLD = 0.7  # Fuzzy match ratio


async def verifier_node(state: EngineState) -> EngineState:
    """
    Verifier node: verify each publish receipt.
    Day 1: Mock implementation. Day 6: Real HTTPX + Playwright verification.
    """
    if not state.publish_receipts:
        state.errors.append("No publish receipts to verify")
        state.current_node = "ERROR"
        return state

    reports = []

    for receipt in state.publish_receipts:
        report = await _verify_receipt(receipt)
        reports.append(report)
        insert_verification_report(report)

    state.verification_reports = reports
    state.current_node = "COMPLETED"
    return state


async def _verify_receipt(receipt: PublishReceipt) -> VerificationReport:
    """
    Verify a single publish receipt.
    Day 1: Mock. Day 6: Real HTTPX GET + DOM check + Playwright screenshot.
    """
    start_time = time.perf_counter()

    # Day 1: Mock verification (always passes for dry-run)
    await asyncio.sleep(0.05)  # Simulate 15s wait + HTTP call

    latency_ms = int((time.perf_counter() - start_time) * 1000)

    return VerificationReport(
        publish_receipt_id=receipt.id,
        verified=True,
        http_status=200,
        content_match=True,
        screenshot_path=None,  # Day 6: Playwright screenshot path
        error_message=None,
        verified_at=datetime.now(UTC),
        latency_ms=latency_ms,
    )


# --- Day 6+ Real Verification (Stubs) ---


class RealVerifier:
    """
    Day 6: Real implementation using HTTPX + Playwright.
    """

    def __init__(self, delay_seconds: int = VERIFICATION_DELAY_SECONDS):
        self.delay_seconds = delay_seconds

    async def verify(self, receipt: PublishReceipt) -> VerificationReport:
        start_time = time.perf_counter()

        # Wait for propagation
        await asyncio.sleep(self.delay_seconds)

        # HTTP check
        http_status, content_match, error = await self._http_check(receipt)

        # Screenshot (Playwright)
        screenshot_path = None
        if http_status == 200:
            screenshot_path = await self._capture_screenshot(receipt.post_url)

        latency_ms = int((time.perf_counter() - start_time) * 1000)

        return VerificationReport(
            publish_receipt_id=receipt.id,
            verified=(http_status == 200 and content_match),
            http_status=http_status,
            content_match=content_match,
            screenshot_path=screenshot_path,
            error_message=error,
            verified_at=datetime.now(UTC),
            latency_ms=latency_ms,
        )

    async def _http_check(
        self, receipt: PublishReceipt
    ) -> tuple[int, bool, str | None]:
        """Fetch live URL and check content matches draft."""
        try:
            async with httpx.AsyncClient(timeout=HTTP_TIMEOUT_SECONDS) as client:
                resp = await client.get(receipt.post_url, follow_redirects=True)
                http_status = resp.status_code

                if http_status != 200:
                    return http_status, False, f"HTTP {http_status}"

                # Fuzzy content match (Day 6: implement with difflib or similar)
                # For now, assume match if page loads
                content_match = True
                return http_status, content_match, None

        except httpx.TimeoutException:
            return 0, False, "Timeout"
        except httpx.RequestError as e:
            return 0, False, f"Request error: {e}"

    async def _capture_screenshot(self, url: str) -> str | None:
        """Capture screenshot via Playwright."""
        try:
            from playwright.async_api import async_playwright

            async with async_playwright() as p:
                browser = await p.chromium.launch(headless=True)
                page = await browser.new_page(viewport={"width": 1280, "height": 720})
                await page.goto(url, wait_until="networkidle", timeout=30000)
                path = f"artifacts/verify_{urlparse(url).netloc}_{int(time.time())}.png"
                await page.screenshot(path=path, full_page=True)
                await browser.close()
                return path
        except BaseException:  # noqa: BLE001
            return None


# CLI for standalone testing
if __name__ == "__main__":
    import asyncio

    from src.nodes.creator import creator_node
    from src.nodes.critic import critic_node
    from src.nodes.publisher import publisher_node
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
        state = await verifier_node(state)

        print(f"Verified {len(state.verification_reports)} posts:")
        for report in state.verification_reports:
            print(
                f"  - Receipt {report.publish_receipt_id[:8]}: "
                f"verified={report.verified}, "
                f"http={report.http_status}, "
                f"match={report.content_match}, "
                f"latency={report.latency_ms}ms"
            )

    asyncio.run(main())
