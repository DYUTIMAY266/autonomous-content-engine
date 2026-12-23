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

from src.schemas.models import EngineState, PublishReceipt, VerificationReport
from src.storage.db import insert_verification_report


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
