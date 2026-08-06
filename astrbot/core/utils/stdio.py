"""Process standard-stream encoding helpers."""

import os
import sys


def configure_windows_stdio() -> None:
    """Configure real Windows streams without mutating test StringIO objects."""
    if os.name != "nt":
        return
    for stream in (getattr(sys, "stdout", None), getattr(sys, "stderr", None)):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is None or not hasattr(stream, "buffer"):
            continue
        try:
            reconfigure(encoding="utf-8", errors="backslashreplace", line_buffering=True)
        except (AttributeError, OSError, ValueError):
            continue
