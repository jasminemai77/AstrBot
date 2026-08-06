"""Focused safety contracts for Iris memory writes."""

from pathlib import Path


def test_iris_memory_write_contract_uses_user_scope_and_safe_result() -> None:
    """Ensure memory writes are bounded, single-attempt, and never echo content."""

    root = Path(__file__).resolve().parents[2]
    source = (root / "data/plugins/astrbot_plugin_iris_memory/main.py").read_text(
        encoding="utf-8"
    )
    assert "len(content) > 1024" in source
    assert 'event.get_extra("iris_memory_save_attempted", False)' in source
    assert 'event.set_extra("iris_memory_save_attempted", True)' in source
    assert "get_user_id(event) or " + '""' in source
    assert 'return "Memory saved for the current user scope."' in source
    assert 'return f"已保存记忆：{content}"' not in source
