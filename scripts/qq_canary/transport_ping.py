"""Run one prearmed, redacted QQ Transport Ping validation."""

from __future__ import annotations

import asyncio
import uuid

import httpx

from .config import CanaryConfig
from .log_observer import LogObserver
from .redaction import stable_hash


async def _run() -> int:
    """Prearm, send one Ping, and report only redacted transport evidence.

    Returns:
        Zero when all three inbound layers are observed, otherwise one.
    """
    config = CanaryConfig.from_environment()
    observer = LogObserver(config.stdout_log, config.stderr_log)
    session = await observer.prearm()
    await asyncio.wait_for(session.ready.wait(), timeout=10)
    ready = bool(session.task and not session.task.done() and session.ready.is_set())
    print(f"observer_prearmed={'PASS' if ready else 'FAIL'}")
    print(f"observer_generation={session.generation}")
    print(f"stdout_prearm_offset={session.offsets.stdout}")
    print(f"stderr_prearm_offset={session.offsets.stderr}")
    if not ready:
        await observer.close_and_backfill(session, session.generation)
        print("observer_backfill_completed=PASS")
        print(f"log_rotation_detected={str(session.log_rotation_detected).lower()}")
        print("transport_ping_sent=NOT_RUN")
        print("send_action_http_status=NOT_RUN")
        print("send_action_onebot_status=NOT_RUN")
        print("send_action_retcode=NOT_RUN")
        print("message_id_present=NOT_RUN")
        print("send_target_verified=NOT_RUN")
        print("aiocqhttp_raw_event_received=NOT_DETERMINED")
        print("astrbot_event_bus_received=NOT_DETERMINED")
        print("harness_inbound_detection=NOT_DETERMINED")
        print("first_failure_boundary=HARNESS_OBSERVER_NOT_READY")
        print("transport_ready=FAIL")
        return 1

    run_id = uuid.uuid4().hex[:12]
    message = f"[QQ-E2E-TRANSPORT-{run_id}]"
    sent = False
    http_status = "NOT_RUN"
    onebot_status = "NOT_RUN"
    retcode = "NOT_RUN"
    message_id_present = "false"
    try:
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(config.send_timeout_seconds)
        ) as client:
            response = await client.post(
                f"{config.peer_http_url.rstrip('/')}/send_private_msg",
                json={"user_id": config.bot_qq, "message": message},
                headers={"Authorization": f"Bearer {config.peer_token}"},
            )
        http_status = str(response.status_code)
        body = response.json()
        onebot_status = str(body.get("status", "")).lower()
        retcode = str(body.get("retcode", ""))
        message_id_present = str(
            (body.get("data") or {}).get("message_id") is not None
        ).lower()
        sent = (
            response.status_code == 200
            and onebot_status == "ok"
            and retcode == "0"
            and message_id_present == "true"
        )
    except (httpx.HTTPError, ValueError):
        sent = False

    if sent:
        await asyncio.sleep(45)
    evidence = await observer.close_and_backfill(session, session.generation)
    result = observer.classify_transport_ping(evidence, run_id, stable_hash(message))
    print("observer_backfill_completed=PASS")
    print(f"log_rotation_detected={str(session.log_rotation_detected).lower()}")
    print(f"transport_ping_sent={'PASS' if sent else 'FAIL'}")
    print(f"send_action_http_status={http_status}")
    print(f"send_action_onebot_status={onebot_status}")
    print(f"send_action_retcode={retcode}")
    print(f"message_id_present={message_id_present}")
    print(f"send_target_verified={'PASS' if sent else 'FAIL'}")
    print(
        "aiocqhttp_raw_event_received="
        f"{'PASS' if result.aiocqhttp_raw_event_received else 'FAIL'}"
    )
    print(
        "astrbot_event_bus_received="
        f"{'PASS' if result.astrbot_event_bus_received else 'FAIL'}"
    )
    print(
        "harness_inbound_detection="
        f"{'PASS' if result.harness_inbound_detection else 'FAIL'}"
    )
    if not sent:
        boundary = "SEND_ACTION_FAILED"
    elif (
        result.aiocqhttp_raw_event_received
        and result.astrbot_event_bus_received
        and result.harness_inbound_detection
    ):
        boundary = "NONE"
    elif result.aiocqhttp_raw_event_received:
        boundary = "ASTRBOT_EVENT_BUS_INBOUND_MISSING"
    else:
        boundary = "ASTRBOT_INBOUND_NOT_OBSERVED"
    print(f"first_failure_boundary={boundary}")
    print(f"transport_ready={'PASS' if boundary == 'NONE' else 'FAIL'}")
    return 0 if boundary == "NONE" else 1


def main() -> int:
    """Run the one-shot Transport Ping module.

    Returns:
        Process exit code from the validation.
    """
    return asyncio.run(_run())


if __name__ == "__main__":
    raise SystemExit(main())
