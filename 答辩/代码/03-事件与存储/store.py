from __future__ import annotations

import json
import os
import re
import sqlite3
from pathlib import Path
from typing import Dict, Iterable, List, Optional

from .models import Event, Evidence, TranscriptSegment, utc_now


def _safe_course_dirname(course_id: str) -> str:
    value = re.sub(r"[^A-Za-z0-9._-]+", "_", course_id).strip("._")
    if not value:
        raise ValueError("course_id 无法转换为安全目录名")
    return value


def _atomic_write_json(path: Path, payload: Dict[str, object]) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    with tmp.open("w", encoding="utf-8", newline="\n") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
        handle.flush()
        os.fsync(handle.fileno())
    tmp.replace(path)


class CourseStore:
    """单课程独立 SQLite 状态与 JSONL 导出。"""

    def __init__(self, run_root: Path, course_id: str) -> None:
        self.run_root = Path(run_root)
        self.course_id = course_id
        self.course_dir = self.run_root / _safe_course_dirname(course_id)
        self.course_dir.mkdir(parents=True, exist_ok=True)
        self.db_path = self.course_dir / "state.sqlite3"
        self.events_path = self.course_dir / "events.jsonl"
        self.revisions_path = self.course_dir / "event_revisions.jsonl"
        self.segments_path = self.course_dir / "segments.jsonl"
        self.segment_revisions_path = self.course_dir / "segment_revisions.jsonl"
        self.errors_path = self.course_dir / "errors.jsonl"
        self.checkpoint_path = self.course_dir / "checkpoint.json"
        self.manifest_path = self.course_dir / "manifest.json"

        self._conn = sqlite3.connect(str(self.db_path))
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA synchronous=FULL")
        self._init_schema()
        for path in (
            self.events_path,
            self.revisions_path,
            self.segments_path,
            self.segment_revisions_path,
            self.errors_path,
        ):
            path.touch(exist_ok=True)

    def _init_schema(self) -> None:
        self._conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS segments (
                segment_id TEXT PRIMARY KEY,
                course_id TEXT NOT NULL,
                voice_id TEXT NOT NULL,
                seq_index INTEGER NOT NULL,
                start_ms INTEGER NOT NULL,
                end_ms INTEGER NOT NULL,
                text TEXT NOT NULL,
                stable INTEGER NOT NULL,
                final INTEGER NOT NULL,
                processed INTEGER NOT NULL DEFAULT 0,
                received_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS events (
                event_id TEXT PRIMARY KEY,
                course_id TEXT NOT NULL,
                intent_type TEXT NOT NULL,
                intent_types TEXT,
                start_ms INTEGER NOT NULL,
                end_ms INTEGER,
                status TEXT NOT NULL,
                confidence REAL NOT NULL,
                revision INTEGER NOT NULL,
                model_version TEXT NOT NULL,
                prompt_version TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS event_evidence (
                event_id TEXT NOT NULL,
                segment_id TEXT NOT NULL,
                position INTEGER NOT NULL,
                start_ms INTEGER NOT NULL,
                end_ms INTEGER NOT NULL,
                text TEXT NOT NULL,
                intent_types TEXT,
                PRIMARY KEY (event_id, segment_id),
                FOREIGN KEY (event_id) REFERENCES events(event_id)
            );

            CREATE TABLE IF NOT EXISTS event_revisions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                event_id TEXT NOT NULL,
                revision INTEGER NOT NULL,
                payload_json TEXT NOT NULL,
                created_at TEXT NOT NULL,
                UNIQUE (event_id, revision)
            );

            CREATE TABLE IF NOT EXISTS run_state (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );
            """
        )
        columns = {
            row["name"] for row in self._conn.execute("PRAGMA table_info(events)")
        }
        if "intent_types" not in columns:
            self._conn.execute("ALTER TABLE events ADD COLUMN intent_types TEXT")
        evidence_columns = {
            row["name"] for row in self._conn.execute("PRAGMA table_info(event_evidence)")
        }
        if "intent_types" not in evidence_columns:
            self._conn.execute("ALTER TABLE event_evidence ADD COLUMN intent_types TEXT")
        self._conn.commit()

    def close(self) -> None:
        self._conn.commit()
        self._conn.close()

    def __enter__(self) -> "CourseStore":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    def set_state(self, key: str, value: object) -> None:
        raw = json.dumps(value, ensure_ascii=False)
        self._conn.execute(
            "INSERT INTO run_state(key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, raw),
        )
        self._conn.commit()

    def get_state(self, key: str, default: object = None) -> object:
        row = self._conn.execute(
            "SELECT value FROM run_state WHERE key = ?", (key,)
        ).fetchone()
        if row is None:
            return default
        return json.loads(row["value"])

    def ingest_segment(self, segment: TranscriptSegment) -> bool:
        cursor = self._conn.execute(
            """
            INSERT INTO segments(
                segment_id, course_id, voice_id, seq_index, start_ms, end_ms,
                text, stable, final, processed, received_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?)
            ON CONFLICT(segment_id) DO UPDATE SET
                start_ms=excluded.start_ms,
                end_ms=excluded.end_ms,
                text=excluded.text,
                stable=excluded.stable,
                final=excluded.final,
                received_at=excluded.received_at
            """,
            (
                segment.segment_id,
                segment.course_id,
                segment.voice_id,
                segment.index,
                segment.start_ms,
                segment.end_ms,
                segment.text,
                int(segment.stable),
                int(segment.final),
                utc_now(),
            ),
        )
        self._conn.commit()
        inserted = cursor.rowcount > 0
        if inserted:
            with self.segment_revisions_path.open("a", encoding="utf-8", newline="\n") as handle:
                handle.write(json.dumps(segment.to_dict(), ensure_ascii=False) + "\n")
        return inserted


    def get_segment(self, segment_id: str) -> Optional[TranscriptSegment]:
        row = self._conn.execute(
            "SELECT * FROM segments WHERE segment_id = ?", (segment_id,)
        ).fetchone()
        if row is None:
            return None
        return TranscriptSegment(
            course_id=row["course_id"],
            voice_id=row["voice_id"],
            index=row["seq_index"],
            start_ms=row["start_ms"],
            end_ms=row["end_ms"],
            text=row["text"],
            stable=bool(row["stable"]),
            final=bool(row["final"]),
        )

    def is_segment_processed(self, segment_id: str) -> bool:
        return self.is_processed(segment_id)

    def is_processed(self, segment_id: str) -> bool:
        row = self._conn.execute(
            "SELECT processed FROM segments WHERE segment_id = ?", (segment_id,)
        ).fetchone()
        return bool(row and row["processed"])

    def mark_processed(self, segment_id: str) -> None:
        self._conn.execute(
            "UPDATE segments SET processed = 1 WHERE segment_id = ?", (segment_id,)
        )
        self._conn.commit()

    def recent_segments(self, limit: int = 8) -> List[TranscriptSegment]:
        rows = self._conn.execute(
            "SELECT * FROM segments ORDER BY start_ms DESC, seq_index DESC LIMIT ?",
            (limit,),
        ).fetchall()
        rows = list(reversed(rows))
        return [
            TranscriptSegment(
                course_id=row["course_id"],
                voice_id=row["voice_id"],
                index=row["seq_index"],
                start_ms=row["start_ms"],
                end_ms=row["end_ms"],
                text=row["text"],
                stable=bool(row["stable"]),
                final=bool(row["final"]),
            )
            for row in rows
        ]

    def last_processed_audio_ms(self) -> int:
        value = self.get_state("last_processed_audio_ms", 0)
        return int(value or 0)

    def set_active_event_id(self, event_id: Optional[str]) -> None:
        self.set_state("active_event_id", event_id)

    def active_event_id(self) -> Optional[str]:
        value = self.get_state("active_event_id", None)
        return str(value) if value else None

    def get_active_event(self) -> Optional[Event]:
        event_id = self.active_event_id()
        if not event_id:
            return None
        return self.get_event(event_id)

    def get_event(self, event_id: str) -> Optional[Event]:
        row = self._conn.execute(
            "SELECT * FROM events WHERE event_id = ?", (event_id,)
        ).fetchone()
        if row is None:
            return None
        evidence_rows = self._conn.execute(
            "SELECT * FROM event_evidence WHERE event_id = ? ORDER BY position",
            (event_id,),
        ).fetchall()
        evidence = [
            Evidence(
                segment_id=item["segment_id"],
                start_ms=item["start_ms"],
                end_ms=item["end_ms"],
                text=item["text"],
                intent_types=tuple(
                    json.loads(item["intent_types"] or "[]")
                ),
            )
            for item in evidence_rows
        ]
        return Event(
            event_id=row["event_id"],
            course_id=row["course_id"],
            intent_types=(
                json.loads(row["intent_types"])
                if row["intent_types"]
                else [row["intent_type"]]
            ),
            start_ms=row["start_ms"],
            end_ms=row["end_ms"],
            status=row["status"],
            evidence=evidence,
            confidence=row["confidence"],
            revision=row["revision"],
            model_version=row["model_version"],
            prompt_version=row["prompt_version"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )

    def save_event(self, event: Event) -> None:
        with self._conn:
            self._conn.execute(
                """
                INSERT INTO events(
                    event_id, course_id, intent_type, intent_types, start_ms, end_ms, status,
                    confidence, revision, model_version, prompt_version,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(event_id) DO UPDATE SET
                    intent_type=excluded.intent_type,
                    intent_types=excluded.intent_types,
                    start_ms=excluded.start_ms,
                    end_ms=excluded.end_ms,
                    status=excluded.status,
                    confidence=excluded.confidence,
                    revision=excluded.revision,
                    model_version=excluded.model_version,
                    prompt_version=excluded.prompt_version,
                    updated_at=excluded.updated_at
                """,
                (
                    event.event_id,
                    event.course_id,
                    event.intent_type,
                    json.dumps(event.intent_types, ensure_ascii=False),
                    event.start_ms,
                    event.end_ms,
                    event.status,
                    event.confidence,
                    event.revision,
                    event.model_version,
                    event.prompt_version,
                    event.created_at,
                    event.updated_at,
                ),
            )
            for position, item in enumerate(event.evidence):
                self._conn.execute(
                    """
                    INSERT INTO event_evidence(
                        event_id, segment_id, position, start_ms, end_ms, text, intent_types
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(event_id, segment_id) DO UPDATE SET
                        position=excluded.position,
                        start_ms=excluded.start_ms,
                        end_ms=excluded.end_ms,
                        text=excluded.text,
                        intent_types=excluded.intent_types
                    """,
                    (
                        event.event_id,
                        item.segment_id,
                        position,
                        item.start_ms,
                        item.end_ms,
                        item.text,
                        json.dumps(list(item.intent_types), ensure_ascii=False),
                    ),
                )
            self._conn.execute(
                "INSERT OR IGNORE INTO event_revisions(event_id, revision, payload_json, created_at) "
                "VALUES (?, ?, ?, ?)",
                (
                    event.event_id,
                    event.revision,
                    json.dumps(event.to_dict(), ensure_ascii=False),
                    utc_now(),
                ),
            )
        self.export_events()
        self.export_revisions()

    def delete_event_evidence(self, event_id: str, segment_id: str) -> None:
        with self._conn:
            self._conn.execute(
                "DELETE FROM event_evidence WHERE event_id = ? AND segment_id = ?",
                (event_id, segment_id),
            )

    def find_event_by_segment(self, segment_id: str) -> Optional[str]:
        row = self._conn.execute(
            "SELECT event_id FROM event_evidence WHERE segment_id = ? LIMIT 1",
            (segment_id,),
        ).fetchone()
        return str(row["event_id"]) if row is not None else None

    def retract_event(self, event: Event, payload: Dict[str, object]) -> None:
        """删除候选事件，并保留一条审计修订；对外事件流不再包含它。"""
        with self._conn:
            self._conn.execute(
                "INSERT OR IGNORE INTO event_revisions(event_id, revision, payload_json, created_at) "
                "VALUES (?, ?, ?, ?)",
                (
                    event.event_id,
                    int(payload.get("revision", event.revision + 1)),
                    json.dumps(payload, ensure_ascii=False),
                    utc_now(),
                ),
            )
            self._conn.execute(
                "DELETE FROM event_evidence WHERE event_id = ?", (event.event_id,)
            )
            self._conn.execute(
                "DELETE FROM events WHERE event_id = ?", (event.event_id,)
            )
        if self.active_event_id() == event.event_id:
            self.set_active_event_id(None)
        self.export_events()
        self.export_revisions()

    def list_events(self) -> List[Event]:
        rows = self._conn.execute(
            "SELECT event_id FROM events ORDER BY start_ms, event_id"
        ).fetchall()
        events: List[Event] = []
        for row in rows:
            event = self.get_event(row["event_id"])
            if event is not None:
                events.append(event)
        return events

    def count_events(self) -> int:
        row = self._conn.execute("SELECT COUNT(*) AS n FROM events").fetchone()
        return int(row["n"])

    def count_revisions(self) -> int:
        row = self._conn.execute("SELECT COUNT(*) AS n FROM event_revisions").fetchone()
        return int(row["n"])

    def export_events(self) -> None:
        events = self.list_events()
        tmp = self.events_path.with_suffix(".jsonl.tmp")
        with tmp.open("w", encoding="utf-8", newline="\n") as handle:
            for event in events:
                handle.write(json.dumps(event.to_dict(), ensure_ascii=False) + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        tmp.replace(self.events_path)

    def export_segments(self) -> None:
        rows = self._conn.execute(
            "SELECT * FROM segments ORDER BY start_ms, voice_id, seq_index"
        ).fetchall()
        tmp = self.segments_path.with_suffix(".jsonl.tmp")
        with tmp.open("w", encoding="utf-8", newline="\n") as handle:
            for row in rows:
                payload = {
                    "segment_id": row["segment_id"],
                    "course_id": row["course_id"],
                    "voice_id": row["voice_id"],
                    "index": row["seq_index"],
                    "start_ms": row["start_ms"],
                    "end_ms": row["end_ms"],
                    "text": row["text"],
                    "stable": bool(row["stable"]),
                    "final": bool(row["final"]),
                }
                handle.write(json.dumps(payload, ensure_ascii=False) + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        tmp.replace(self.segments_path)

    def export_revisions(self) -> None:
        rows = self._conn.execute(
            "SELECT payload_json FROM event_revisions ORDER BY id"
        ).fetchall()
        tmp = self.revisions_path.with_suffix(".jsonl.tmp")
        with tmp.open("w", encoding="utf-8", newline="\n") as handle:
            for row in rows:
                handle.write(row["payload_json"] + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        tmp.replace(self.revisions_path)

    def append_error(self, payload: Dict[str, object]) -> None:
        record = {"created_at": utc_now()}
        record.update(payload)
        with self.errors_path.open("a", encoding="utf-8", newline="\n") as handle:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")
            handle.flush()
            os.fsync(handle.fileno())

    def write_checkpoint(self, **extra: object) -> None:
        payload: Dict[str, object] = {
            "course_id": self.course_id,
            "last_processed_audio_ms": self.last_processed_audio_ms(),
            "active_event_id": self.active_event_id(),
            "updated_at": utc_now(),
        }
        payload.update(extra)
        _atomic_write_json(self.checkpoint_path, payload)

    def write_manifest(self, payload: Dict[str, object]) -> None:
        _atomic_write_json(self.manifest_path, payload)

    def load_manifest(self) -> Optional[Dict[str, object]]:
        if not self.manifest_path.exists():
            return None
        with self.manifest_path.open("r", encoding="utf-8") as handle:
            return json.load(handle)
