import importlib.util
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

_MODULE_PATH = (
    Path(__file__).parents[2]
    / "data"
    / "plugins"
    / "astrbot_plugin_iris_memory"
    / "iris_memory"
    / "services"
    / "explicit_memory.py"
)
_SPEC = importlib.util.spec_from_file_location("explicit_memory", _MODULE_PATH)
_MODULE = importlib.util.module_from_spec(_SPEC)
assert _SPEC and _SPEC.loader
sys.modules["explicit_memory"] = _MODULE
_SPEC.loader.exec_module(_MODULE)

ExplicitMemoryRepository = _MODULE.ExplicitMemoryRepository
MemoryScopeResolver = _MODULE.MemoryScopeResolver
content_is_secret = _MODULE.content_is_secret
parse_fact = _MODULE.parse_fact
is_explicit_fact_replacement = _MODULE.is_explicit_fact_replacement

"""(
    ExplicitMemoryRepository,
    MemoryScopeResolver,
    content_is_secret,
    parse_fact,
)"""


def test_parse_fact_and_secret_filter():
    assert parse_fact("我的测试代号是‘月港64’") == ("测试代号", "月港64")
    assert parse_fact("我的测试代号更改为‘云桥81’，旧值不再有效，以后以新值为准") == (
        "测试代号",
        "云桥81",
    )
    assert content_is_secret("API Key is sk-test")


@pytest.mark.parametrize(
    ("statement", "expected"),
    [
        ("我的测试代号更改为黎明777", ("测试代号", "黎明777")),
        ("我的测试代号改成黎明777", ("测试代号", "黎明777")),
        ("我的测试代号更新为黎明777", ("测试代号", "黎明777")),
        (
            "我的测试代号是黎明777，旧值不再有效，以后以新值为准",
            ("测试代号", "黎明777"),
        ),
    ],
)
def test_parse_explicit_replacement_as_same_fact(statement, expected):
    assert is_explicit_fact_replacement(statement)
    assert parse_fact(statement) == expected


def test_repository_idempotency_and_supersede(tmp_path):
    repo = ExplicitMemoryRepository(tmp_path / "explicit.db")
    event = SimpleNamespace(
        get_sender_id=lambda: "u1",
        get_group_id=lambda: "g1",
        get_platform_name=lambda: "qq",
    )
    scope = MemoryScopeResolver.resolve(event, "persona-a")
    first, old = repo.commit(scope, "测试代号", "月港64", "e1", "k1")
    repo.activate(first["record_id"], old)
    assert first["record_id"] and old is None
    second, superseded = repo.commit(scope, "测试代号", "云桥81", "e2", "k2")
    repo.activate(second["record_id"], superseded)
    assert superseded == first["record_id"]
    rows = repo.search(scope, "测试代号")
    assert len(rows) == 1 and rows[0]["record_id"] == second["record_id"]
    assert repo.find_idempotent("k1")["record_id"] == first["record_id"]


def test_current_search_filters_superseded_candidates(tmp_path):
    repo = ExplicitMemoryRepository(tmp_path / "explicit.db")
    scope = _MODULE.MemoryScopeValue("qq", "u1", "persona-a", "")
    old, _ = repo.commit(scope, "测试代号", "衡链127", "e1", "k1")
    repo.activate(old["record_id"], None)
    new, predecessor = repo.commit(scope, "测试代号", "黎明777", "e2", "k2")
    repo.activate(new["record_id"], predecessor)

    candidates = repo.ranked_candidates(scope, "测试代号")
    current = repo.search(scope, "测试代号")

    assert [row["record_id"] for row in candidates] == [
        new["record_id"],
        old["record_id"],
    ]
    assert candidates[0]["status"] == "ACTIVE"
    assert candidates[1]["status"] == "SUPERSEDED"
    assert [row["record_id"] for row in current] == [new["record_id"]]


def test_real_legacy_update_text_keeps_one_canonical_current_fact(tmp_path):
    """Legacy wording and U2 update grammar share the same fact-key record."""

    repo = ExplicitMemoryRepository(tmp_path / "explicit.db")
    scope = _MODULE.MemoryScopeValue("qq", "u1", "persona-a", "")
    old_text = "我的最终记忆模块验收代号已经更改为云桥591，此前的验收代号不再有效，以云桥591为准。"
    update_text = "[MEM-FINAL-U2-RETRY]更新我的最终记忆模块验收代号为云璃831"
    old_key, old_value = parse_fact(old_text)
    new_key, new_value = parse_fact(update_text)

    assert old_key == new_key == "最终记忆模块验收代号"
    old, _ = repo.commit(scope, old_key, old_value, "e1", "k1")
    repo.activate(old["record_id"], None)
    new, predecessor = repo.commit(scope, new_key, new_value, "e2", "k2")
    superseded_count = repo.activate(new["record_id"], predecessor)

    assert superseded_count == 1
    assert repo.record(old["record_id"])["status"] == "SUPERSEDED"
    assert (
        repo.search(scope, "我的最终记忆模块验收代号是什么？")[0]["fact_value"]
        == "云璃831"
    )


@pytest.mark.parametrize("persona", [None, ""])
def test_scope_resolver_fail_closed(persona):
    event = SimpleNamespace(get_sender_id=lambda: "u1", get_group_id=lambda: "g1")
    assert MemoryScopeResolver.resolve(event, persona) is None
