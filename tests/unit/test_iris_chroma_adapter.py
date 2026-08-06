"""Focused contracts for the Iris Chroma compatibility boundary."""

import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

ROOT = Path(__file__).resolve().parents[2]
IRIS_PLUGIN_ROOT = ROOT / "data/plugins/astrbot_plugin_iris_memory"
if str(IRIS_PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(IRIS_PLUGIN_ROOT))

from iris_memory.storage.chroma_backend_adapter import (  # noqa: E402
    ChromaBackendAdapter,
)


def test_chroma_backend_adapter_uses_persistent_client_without_reset() -> None:
    """Ensure the adapter only uses Chroma's local public persistence API."""

    persistent_client = Mock(return_value=object())
    chromadb_module = SimpleNamespace(PersistentClient=persistent_client)
    settings_class = Mock(side_effect=lambda **kwargs: kwargs)

    client = ChromaBackendAdapter.create_persistent_client(
        ROOT / ".pytest-tmp-memory",
        chromadb_module=chromadb_module,
        settings_class=settings_class,
    )

    assert client is persistent_client.return_value
    settings_class.assert_called_once_with(anonymized_telemetry=False)
    persistent_client.assert_called_once()
    _, kwargs = persistent_client.call_args
    assert kwargs["settings"] == {"anonymized_telemetry": False}
    assert "allow_reset" not in kwargs
