"""Layered memory store (M2-M6) with conflict resolution and scope isolation."""

from __future__ import annotations

import hashlib
import json
import threading
import time
from contextlib import closing
from dataclasses import asdict, dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Any

from astrbot.core.agent.evidence_store import AgentEvidenceStore


class MemoryType(StrEnum):
    EPISODIC = "episodic"
    SEMANTIC = "semantic"
    PERSON_PROFILE = "person_profile"
    RELATIONSHIP = "relationship"
    REFLECTION = "reflection"


class MemoryStatus(StrEnum):
    ACTIVE = "active"
    CONFIRMED = "confirmed"
    CONFLICT = "conflict"
    DECAYED = "decayed"
    EXPIRED = "expired"
    DELETED = "deleted"


@dataclass(slots=True)
class MemoryEntry:
    """One long-term memory record."""

    memory_id: str = ""
    subject_id: str = ""
    scope: str = "global"
    memory_type: MemoryType = MemoryType.EPISODIC
    content: str = ""
    source_event_ids: list[str] = field(default_factory=list)
    confidence: float = 0.5
    created_at: float = 0.0
    last_confirmed_at: float = 0.0
    expires_at: float = 0.0
    status: MemoryStatus = MemoryStatus.ACTIVE

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["memory_type"] = str(self.memory_type)
        d["status"] = str(self.status)
        return d


class LayeredMemoryStore:
    """Persist layered memories with conflict-aware lifecycle management.

    Design constraints:
    - Memories are scoped by (scope, subject_id) for cross-group isolation.
    - Single-session data never auto-promotes to permanent personality.
    - Write operations are designed for Background Cognitive Lane (async-safe).
    """

    CONFIRMATION_THRESHOLD = 2
    MAX_ENTRIES_PER_SCOPE = 200

    def __init__(self, database_path: Path | None = None) -> None:
        self.database_path = database_path or (
            Path(AgentEvidenceStore(None).database_path).parent / "layered_memory.db"
        )
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._initialize()

    def _connect(self):
        import sqlite3
        conn = sqlite3.connect(str(self.database_path), timeout=5)
        conn.row_factory = sqlite3.Row
        return closing(conn)

    def _initialize(self) -> None:
        import sqlite3
        with self._lock, self._connect() as conn:
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS memories (
                    memory_id TEXT PRIMARY KEY,
                    subject_id TEXT NOT NULL,
                    scope TEXT NOT NULL,
                    memory_type TEXT NOT NULL,
                    content TEXT NOT NULL,
                    source_event_ids_json TEXT NOT NULL DEFAULT '[]',
                    confidence REAL NOT NULL DEFAULT 0.5,
                    created_at REAL NOT NULL,
                    last_confirmed_at REAL NOT NULL,
                    expires_at REAL NOT NULL DEFAULT 0.0,
                    status TEXT NOT NULL DEFAULT 'active'
                );
                CREATE INDEX IF NOT EXISTS idx_memories_scope_subject
                    ON memories(scope, subject_id, memory_type, status);
                CREATE INDEX IF NOT EXISTS idx_memories_expires
                    ON memories(expires_at) WHERE expires_at > 0 AND status = 'active';
            """)
            conn.commit()

    @staticmethod
    def _hash(content: str, subject_id: str) -> str:
        raw = f"{subject_id}:{content}".encode("utf-8")
        return hashlib.sha256(raw).hexdigest()[:20]

    def add(
        self,
        *,
        subject_id: str,
        scope: str,
        memory_type: MemoryType,
        content: str,
        source_event_ids: list[str] | None = None,
        confidence: float = 0.5,
        ttl_seconds: float | None = None,
    ) -> MemoryEntry:
        """Add a new memory entry. Returns None if duplicate exists."""
        now = time.time()
        memory_id = self._hash(content, subject_id)
        expires_at = now + ttl_seconds if ttl_seconds else 0.0

        entry = MemoryEntry(
            memory_id=memory_id,
            subject_id=subject_id,
            scope=scope,
            memory_type=memory_type,
            content=content,
            source_event_ids=list(source_event_ids or []),
            confidence=max(0.0, min(1.0, confidence)),
            created_at=now,
            last_confirmed_at=now,
            expires_at=expires_at,
            status=MemoryStatus.ACTIVE,
        )
        with self._lock, self._connect() as conn:
            existing = conn.execute(
                "SELECT status, confidence FROM memories WHERE memory_id=?",
                (memory_id,),
            ).fetchone()
            if existing:
                current_status = existing["status"]
                if current_status in (MemoryStatus.DELETED, MemoryStatus.EXPIRED):
                    conn.execute(
                        """UPDATE memories SET status=?, confidence=?, last_confirmed_at=?
                        WHERE memory_id=?""",
                        (MemoryStatus.ACTIVE, confidence, now, memory_id),
                    )
                elif current_status == MemoryStatus.ACTIVE:
                    new_conf = min(1.0, existing["confidence"] + 0.1)
                    conn.execute(
                        """UPDATE memories SET confidence=?, last_confirmed_at=?
                        WHERE memory_id=?""",
                        (new_conf, now, memory_id),
                    )
                conn.commit()
                updated = conn.execute(
                    "SELECT * FROM memories WHERE memory_id=?", (memory_id,)
                ).fetchone()
                if updated:
                    return self._row_to_entry(dict(updated))
                return entry

            conn.execute(
                """INSERT INTO memories(
                    memory_id, subject_id, scope, memory_type, content,
                    source_event_ids_json, confidence, created_at,
                    last_confirmed_at, expires_at, status
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    memory_id, subject_id, scope, str(memory_type), content,
                    json.dumps(entry.source_event_ids, ensure_ascii=False),
                    confidence, now, now, expires_at, MemoryStatus.ACTIVE,
                ),
            )
            conn.commit()
        self._prune_scope(scope, subject_id)
        return entry

    def confirm(self, memory_id: str) -> MemoryEntry | None:
        """Confirm a memory, increasing its confidence."""
        now = time.time()
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM memories WHERE memory_id=? AND status IN ('active', 'confirmed')",
                (memory_id,),
            ).fetchone()
            if not row:
                return None
            old_conf = float(row["confidence"])
            new_conf = min(1.0, old_conf + 0.15)
            new_status = (
                str(MemoryStatus.CONFIRMED)
                if new_conf >= 0.8
                else str(MemoryStatus.ACTIVE)
            )
            conn.execute(
                "UPDATE memories SET confidence=?, status=?, last_confirmed_at=? WHERE memory_id=?",
                (new_conf, new_status, now, memory_id),
            )
            conn.commit()
            updated = conn.execute(
                "SELECT * FROM memories WHERE memory_id=?", (memory_id,)
            ).fetchone()
            if updated:
                return self._row_to_entry(dict(updated))
            return None

    def query(
        self,
        *,
        scope: str,
        subject_id: str | None = None,
        memory_type: MemoryType | None = None,
        status: MemoryStatus | None = None,
        limit: int = 20,
    ) -> list[MemoryEntry]:
        """Query memories by scope with optional filters."""
        clauses = ["scope=?"]
        params: list[Any] = [scope]
        if subject_id:
            clauses.append("subject_id=?")
            params.append(subject_id)
        if memory_type:
            clauses.append("memory_type=?")
            params.append(str(memory_type))
        if status:
            clauses.append("status=?")
            params.append(str(status))
        # Exclude deleted/expired by default
        if not status:
            clauses.append("status NOT IN ('deleted', 'expired')")
        sql = f"SELECT * FROM memories WHERE {' AND '.join(clauses)} ORDER BY last_confirmed_at DESC LIMIT ?"
        params.append(limit)
        with self._lock, self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [self._row_to_entry(dict(r)) for r in rows]

    def decay(self, memory_id: str) -> None:
        """Mark a memory as decayed (low confidence over time)."""
        with self._lock, self._connect() as conn:
            conn.execute(
                "UPDATE memories SET status=? WHERE memory_id=?",
                (MemoryStatus.DECAYED, memory_id),
            )
            conn.commit()

    def delete(self, memory_id: str) -> None:
        """Soft-delete a memory."""
        with self._lock, self._connect() as conn:
            conn.execute(
                "UPDATE memories SET status=? WHERE memory_id=?",
                (MemoryStatus.DELETED, memory_id),
            )
            conn.commit()

    def expire_stale(self) -> int:
        """Expire memories past their TTL. Returns count of expired entries."""
        now = time.time()
        with self._lock, self._connect() as conn:
            cursor = conn.execute(
                """UPDATE memories SET status=?
                WHERE expires_at > 0 AND expires_at < ? AND status='active'""",
                (MemoryStatus.EXPIRED, now),
            )
            conn.commit()
            return cursor.rowcount

    def _prune_scope(self, scope: str, subject_id: str) -> None:
        with self._lock, self._connect() as conn:
            count = conn.execute(
                "SELECT COUNT(*) FROM memories WHERE scope=? AND subject_id=? AND status='active'",
                (scope, subject_id),
            ).fetchone()[0]
            if count > self.MAX_ENTRIES_PER_SCOPE:
                excess = count - self.MAX_ENTRIES_PER_SCOPE
                conn.execute(
                    "UPDATE memories SET status=? WHERE memory_id IN ("
                    "SELECT memory_id FROM memories WHERE scope=? AND subject_id=? "
                    "AND status='active' ORDER BY confidence ASC, last_confirmed_at ASC LIMIT ?)",
                    (MemoryStatus.DECAYED, scope, subject_id, excess),
                )
                conn.commit()

    @staticmethod
    def _row_to_entry(row: dict[str, Any]) -> MemoryEntry:
        return MemoryEntry(
            memory_id=row["memory_id"],
            subject_id=row["subject_id"],
            scope=row["scope"],
            memory_type=MemoryType(row["memory_type"]),
            content=row["content"],
            source_event_ids=json.loads(row.get("source_event_ids_json", "[]")),
            confidence=row["confidence"],
            created_at=row["created_at"],
            last_confirmed_at=row["last_confirmed_at"],
            expires_at=row["expires_at"],
            status=MemoryStatus(row["status"]),
        )
