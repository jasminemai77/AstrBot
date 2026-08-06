"""Narrow controls for the supervised online-debug production mode."""

from __future__ import annotations

import os

ONLINE_DEBUG_PRODUCTION_ENV = "ASTRBOT_ONLINE_DEBUG_PRODUCTION"


def is_online_debug_production_enabled() -> bool:
    """Return whether the explicit supervised online-debug mode is enabled.

    Missing, disabled, and malformed values deliberately preserve the ordinary
    production path. Only the exact value ``"1"`` opts into this narrow mode.

    Returns:
        Whether the supervised online-debug production mode is active.
    """

    return os.environ.get(ONLINE_DEBUG_PRODUCTION_ENV, "").strip() == "1"
