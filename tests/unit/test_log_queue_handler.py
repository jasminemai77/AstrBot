"""Regression tests for resilient WebUI log queue formatting."""

from __future__ import annotations

import logging

from astrbot.core.log import LogBroker, LogQueueHandler


def test_queue_handler_enriches_unfiltered_callback_record() -> None:
    """A callback record without AstrBot extras must not break its task."""
    broker = LogBroker()
    handler = LogQueueHandler(broker)
    handler.setFormatter(
        logging.Formatter(
            "%(ansi_prefix)s[%(asctime)s.%(msecs)03d] %(plugin_tag)s "
            "[%(short_levelname)s]%(astrbot_version_tag)s "
            "[%(source_file)s:%(source_line)d]: %(message)s%(ansi_reset)s"
        )
    )
    record = logging.LogRecord(
        name="external.callback",
        level=logging.INFO,
        pathname="C:/runtime/external_callback.py",
        lineno=19,
        msg="callback connected",
        args=(),
        exc_info=None,
    )

    handler.emit(record)

    assert len(broker.log_cache) == 1
    assert "callback connected" in broker.log_cache[0]["data"]
    assert record.plugin_tag == "[Core]"
    assert record.source_file == "runtime.external_callback"
