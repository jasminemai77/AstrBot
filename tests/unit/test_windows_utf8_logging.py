from __future__ import annotations

import io
import os
import subprocess
import sys

from astrbot.core.log import LogManager, strip_ansi
from astrbot.core.utils.stdio import configure_windows_stdio


def test_strip_ansi_removes_standard_sequences_only() -> None:
    assert strip_ansi("中文\x1b[31m错误\x1b[0m") == "中文错误"
    assert strip_ansi("plain [0m text") == "plain [0m text"


def test_stdio_does_not_reconfigure_stringio(monkeypatch) -> None:
    monkeypatch.setattr(os, "name", "nt")
    stdout = io.StringIO()
    stderr = io.StringIO()
    monkeypatch.setattr(sys, "stdout", stdout)
    monkeypatch.setattr(sys, "stderr", stderr)
    configure_windows_stdio()
    assert stdout.getvalue() == ""
    assert stderr.getvalue() == ""


def test_file_sink_is_utf8_and_non_ansi(tmp_path, monkeypatch) -> None:
    calls: list[dict] = []
    monkeypatch.setattr("astrbot.core.log._loguru.add", lambda *_a, **kw: calls.append(kw) or 1)
    LogManager._add_file_sink(
        file_path=str(tmp_path / "runtime.log"),
        level=20,
        max_mb=1,
        backup_count=2,
        trace=False,
    )
    assert calls[0]["encoding"] == "utf-8"
    assert calls[0]["errors"] == "backslashreplace"
    assert calls[0]["colorize"] is False


def test_utf8_child_process_round_trip(tmp_path) -> None:
    script = tmp_path / "emit.py"
    script.write_text(
        "import sys\n"
        "print('中文日志测试')\n"
        "print('插件未找到，跳过。', file=sys.stderr)\n"
        "print('表情：🚀✨')\n"
        "print('标点：“中文引号”，测试成功。')\n",
        encoding="utf-8",
    )
    result = subprocess.run(
        [sys.executable, "-X", "utf8", "-u", str(script)],
        capture_output=True,
        check=False,
    )
    assert result.returncode == 0
    assert "中文日志测试" in result.stdout.decode("utf-8")
    assert "插件未找到，跳过。" in result.stderr.decode("utf-8")
    assert "🚀✨" in result.stdout.decode("utf-8")
