"""Conversation event store with strict group/user isolation."""

from __future__ import annotations

import hashlib
import json
import threading
import time
from contextlib import closing
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from .evidence_store import AgentEvidenceStore


@dataclass(slots=True)
class ConversationEvent:
    """One normalized conversation event."""

    event_id: str = ""
    group_id: str = ""
    message_id: str = ""
    sender_id: str = ""
    sender_name: str = ""
    timestamp: float = 0.0
    reply_to: str = ""
    mentions: list[str] = field(default_factory=list)
    content_type: str = "text"
    content: str = ""
    image_ids: list[str] = field(default_factory=list)
    topic_ids: list[str] = field(default_factory=list)
    entities: list[str] = field(default_factory=list)
    importance: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class WorkingState:
    """Per-session working state for context-aware responses."""

    session_id: str = ""
    current_topic: str = ""
    current_goal: str = ""
    participants: list[str] = field(default_factory=list)
    pending_tasks: list[str] = field(default_factory=list)
    recent_entities: list[str] = field(default_factory=list)
    resolved_references: dict[str, str] = field(default_factory=dict)
    unresolved_references: list[str] = field(default_factory=list)
    last_user_intent: str = ""
    updated_at: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["updated_at"] = self.updated_at
        return d


class ConversationEventStore:
    """Persist conversation events with strict scope isolation."""

    MAX_EVENTS_PER_SCOPE = 500

    def __init__(self, database_path: Path | None = None) -> None:
        self.database_path = database_path or (
            Path(AgentEvidenceStore(None).database_path).parent / "conversation_events.db"
        )
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._working_states: dict[str, WorkingState] = {}
        self._initialize()

    def _connect(self):
        conn = __import__("sqlite3").connect(str(self.database_path), timeout=5)
        conn.row_factory = __import__("sqlite3").Row
        return closing(conn)

    def _initialize(self) -> None:
        import sqlite3
        with self._lock, self._connect() as conn:
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS conversation_events (
                    event_id TEXT PRIMARY KEY,
                    group_id TEXT NOT NULL,
                    message_id TEXT NOT NULL,
                    sender_id TEXT NOT NULL,
                    sender_name TEXT NOT NULL DEFAULT '',
                    timestamp REAL NOT NULL,
                    reply_to TEXT NOT NULL DEFAULT '',
                    mentions_json TEXT NOT NULL DEFAULT '[]',
                    content_type TEXT NOT NULL DEFAULT 'text',
                    content TEXT NOT NULL DEFAULT '',
                    image_ids_json TEXT NOT NULL DEFAULT '[]',
                    topic_ids_json TEXT NOT NULL DEFAULT '[]',
                    entities_json TEXT NOT NULL DEFAULT '[]',
                    importance REAL NOT NULL DEFAULT 0.0
                );
                CREATE INDEX IF NOT EXISTS idx_events_group_time
                    ON conversation_events(group_id, timestamp);
                CREATE INDEX IF NOT EXISTS idx_events_sender_time
                    ON conversation_events(group_id, sender_id, timestamp);
            """)
            conn.commit()

    @staticmethod
    def _hash_id(value: str) -> str:
        return hashlib.sha256(value.encode()).hexdigest()[:16]

    def record(self, event: ConversationEvent) -> None:
        """Persist one conversation event with scope isolation."""
        with self._lock, self._connect() as conn:
            conn.execute(
                """INSERT OR REPLACE INTO conversation_events(
                    event_id, group_id, message_id, sender_id, sender_name,
                    timestamp, reply_to, mentions_json, content_type, content,
                    image_ids_json, topic_ids_json, entities_json, importance
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    event.event_id or self._hash_id(f"{event.group_id}:{event.message_id}"),
                    event.group_id,
                    event.message_id,
                    event.sender_id,
                    event.sender_name,
                    event.timestamp or time.time(),
                    event.reply_to,
                    json.dumps(event.mentions, ensure_ascii=False),
                    event.content_type,
                    event.content,
                    json.dumps(event.image_ids, ensure_ascii=False),
                    json.dumps(event.topic_ids, ensure_ascii=False),
                    json.dumps(event.entities, ensure_ascii=False),
                    event.importance,
                ),
            )
            conn.commit()
            self._prune_scope(event.group_id)

    def _prune_scope(self, group_id: str) -> None:
        """Keep only the most recent events per scope."""
        with self._lock, self._connect() as conn:
            count = conn.execute(
                "SELECT COUNT(*) FROM conversation_events WHERE group_id=?",
                (group_id,),
            ).fetchone()[0]
            if count > self.MAX_EVENTS_PER_SCOPE:
                excess = count - self.MAX_EVENTS_PER_SCOPE
                conn.execute(
                    """DELETE FROM conversation_events WHERE event_id IN (
                        SELECT event_id FROM conversation_events
                        WHERE group_id=? ORDER BY timestamp ASC LIMIT ?
                    )""",
                    (group_id, excess),
                )
                conn.commit()

    def query_recent(
        self,
        group_id: str,
        *,
        limit: int = 20,
        sender_id: str | None = None,
    ) -> list[dict[str, Any]]:
        """Return recent events for a scope, optionally filtered by sender."""
        with self._lock, self._connect() as conn:
            if sender_id:
                rows = conn.execute(
                    """SELECT * FROM conversation_events
                    WHERE group_id=? AND sender_id=?
                    ORDER BY timestamp DESC LIMIT ?""",
                    (group_id, sender_id, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    """SELECT * FROM conversation_events
                    WHERE group_id=? ORDER BY timestamp DESC LIMIT ?""",
                    (group_id, limit),
                ).fetchall()
            return [dict(r) for r in rows]

    def get_working_state(self, session_id: str) -> WorkingState:
        """Get or create working state for a session."""
        if session_id not in self._working_states:
            self._working_states[session_id] = WorkingState(session_id=session_id)
        return self._working_states[session_id]

    def update_working_state(self, session_id: str, **kwargs: Any) -> WorkingState:
        """Update working state fields and return the new state."""
        state = self.get_working_state(session_id)
        for key, value in kwargs.items():
            if hasattr(state, key):
                setattr(state, key, value)
        state.updated_at = time.time()
        return state

    def resolve_reference(
        self,
        text: str,
        *,
        group_id: str,
        working_state: WorkingState,
        recent_events: list[dict[str, Any]] | None = None,
    ) -> dict[str, str]:
        """Resolve common Chinese referential expressions.

        Returns a dict mapping reference -> resolution.
        """
        events = recent_events or self.query_recent(group_id)
        resolved: dict[str, str] = {}

        # "他/她" → most recent mentioned user
        if any(m in text for m in ("他", "她")):
            for evt in events:
                if evt.get("sender_id") and evt["sender_id"] != working_state.session_id:
                    resolved["他/她"] = evt.get("sender_name") or evt["sender_id"]
                    break

        # "这个/那张/第二个" → most recent image or entity
        if any(m in text for m in ("这个", "这张", "那个", "那张", "第二个", "上一个")):
            for evt in events:
                image_ids = json.loads(evt.get("image_ids_json", "[]"))
                if image_ids:
                    resolved["指代图片"] = image_ids[0]
                    break

        # "刚才/之前" → most recent message content
        if any(m in text for m in ("刚才", "之前", "上面", "前面")):
            for evt in events:
                if evt.get("content"):
                    resolved["刚才/前面"] = evt["content"][:200]
                    break

        # "他说的" → message from the referenced sender
        if "他说的" in text or "她说的" in text:
            ref = resolved.get("他/她", "")
            for evt in events:
                if evt.get("sender_name") == ref or evt.get("sender_id") == ref:
                    if evt.get("content"):
                        resolved["他/她说的"] = evt["content"][:200]
                        break

        # Update working state
        for ref, resolution in resolved.items():
            working_state.resolved_references[ref] = resolution
            if ref in working_state.unresolved_references:
                working_state.unresolved_references.remove(ref)

        return resolved
