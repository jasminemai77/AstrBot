import time
from astrbot.core.agent.watchdog import Watchdog


def test_watchdog_basic_timing():
    w = Watchdog(run_id="test-1", deadline_at=time.monotonic() + 30)
    assert w.run_id == "test-1"
    assert w.elapsed_s >= 0
    assert w.is_expired is False


def test_watchdog_first_token():
    w = Watchdog(run_id="test-2")
    w.record_first_token()
    assert w.first_token_at > 0


def test_watchdog_tool_timing():
    w = Watchdog(run_id="test-3")
    t0 = w.record_tool_start()
    time.sleep(0.05)
    w.record_tool_end(t0)
    assert w.tool_count == 1
    assert w.tool_total_s > 0
    assert w.tool_max_s > 0


def test_watchdog_finish():
    w = Watchdog(run_id="test-4")
    w.finish("COMPLETED")
    assert w.final_status == "COMPLETED"
    assert w.finished_at > 0
    assert w.model_total_s >= 0


def test_watchdog_expired():
    w = Watchdog(run_id="test-5", deadline_at=time.monotonic() - 1)
    assert w.is_expired is True


def test_watchdog_stalled():
    w = Watchdog(run_id="test-6")
    w.last_activity_at = 0.0
    assert w.is_stalled(0.0) is True


def test_watchdog_to_dict():
    w = Watchdog(run_id="test-7")
    w.record_first_token()
    w.finish("COMPLETED")
    d = w.to_dict()
    assert d["run_id"] == "test-7"
    assert d["final_status"] == "COMPLETED"
    assert d["first_token_s"] is not None
