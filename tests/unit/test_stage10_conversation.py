import tempfile
from pathlib import Path

from astrbot.core.agent.conversation_store import (
    ConversationEvent,
    ConversationEventStore,
    WorkingState,
)


def test_record_and_query_event():
    db = Path(tempfile.gettempdir()) / "test_conv_store.db"
    store = ConversationEventStore(database_path=db)
    event = ConversationEvent(
        event_id="evt-1", group_id="group-1", message_id="msg-1",
        sender_id="user-a", sender_name="Alice", content="你好",
        content_type="text", mentions=["user-b"],
    )
    store.record(event)
    events = store.query_recent("group-1")
    assert len(events) >= 1
    assert events[0]["sender_name"] == "Alice"
    assert events[0]["group_id"] == "group-1"


def test_cross_group_isolation():
    db = Path(tempfile.gettempdir()) / "test_conv_iso.db"
    store = ConversationEventStore(database_path=db)
    store.record(ConversationEvent(
        event_id="e1", group_id="group-a", message_id="m1",
        sender_id="u1", content="secret",
    ))
    events = store.query_recent("group-b")
    assert len(events) == 0


def test_sender_filter():
    db = Path(tempfile.gettempdir()) / "test_conv_filter.db"
    store = ConversationEventStore(database_path=db)
    store.record(ConversationEvent(
        event_id="e1", group_id="g1", message_id="m1", sender_id="alice", content="hi"))
    store.record(ConversationEvent(
        event_id="e2", group_id="g1", message_id="m2", sender_id="bob", content="hey"))
    alice = store.query_recent("g1", sender_id="alice")
    assert len(alice) == 1
    assert alice[0]["sender_id"] == "alice"


def test_working_state():
    store = ConversationEventStore(database_path=Path(tempfile.gettempdir()) / "test_ws.db")
    ws = store.get_working_state("session-1")
    assert ws.session_id == "session-1"
    assert ws.current_topic == ""
    ws = store.update_working_state("session-1", current_topic="天气", current_goal="查天气")
    assert ws.current_topic == "天气"
    assert ws.current_goal == "查天气"


def test_resolve_pronoun_reference():
    db = Path(tempfile.gettempdir()) / "test_ref.db"
    store = ConversationEventStore(database_path=db)
    store.record(ConversationEvent(
        event_id="e1", group_id="g1", message_id="m1",
        sender_id="bob", sender_name="Bob", content="今天天气不错",
    ))
    ws = WorkingState(session_id="g1")
    resolved = store.resolve_reference("他刚才说了什么", group_id="g1", working_state=ws)
    assert "他/她" in resolved
    assert resolved["他/她"] == "Bob"


def test_resolve_image_reference():
    db = Path(tempfile.gettempdir()) / "test_ref_img.db"
    store = ConversationEventStore(database_path=db)
    store.record(ConversationEvent(
        event_id="e1", group_id="g1", message_id="m1",
        sender_id="u1", content="看这个", image_ids=["img-001"],
    ))
    ws = WorkingState(session_id="g1")
    resolved = store.resolve_reference("这张图片是什么", group_id="g1", working_state=ws)
    assert "指代图片" in resolved
    assert resolved["指代图片"] == "img-001"
