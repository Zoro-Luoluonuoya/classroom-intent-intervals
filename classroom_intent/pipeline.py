from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional, Sequence

from .adapters import FakeAsrAdapter, FakeIntentAnalyzer, FakeCourseFixture
from .fsm import EventEmitter, EventStateMachine
from .models import Event, RunConfig, TranscriptSegment, utc_now
from .store import CourseStore


@dataclass(frozen=True)
class RunResult:
    course_id: str
    status: str
    processed_new_segments: int
    event_count: int
    manifest_path: str


class Pipeline:
    def __init__(
        self,
        store: CourseStore,
        config: Optional[RunConfig] = None,
        emit: Optional[EventEmitter] = None,
    ) -> None:
        self.store = store
        self.config = config or RunConfig()
        self.fsm = EventStateMachine(store=self.store, config=self.config, emit=emit)

    def _write_manifest(
        self,
        course_id: str,
        source_path: str,
        source_sha256: str,
        audio_duration_ms: int,
        status: str,
        processed_new_segments: int,
        interruption_reason: Optional[str] = None,
        asr_connection_count: int = 1,
    ) -> None:
        existing = self.store.load_manifest() or {}
        started_at = existing.get("started_at") or utc_now()
        events = self.store.list_events()
        if status == "completed":
            last_processed_audio_ms = audio_duration_ms
            tail_unprocessed_ms = 0
        else:
            last_processed_audio_ms = self.store.last_processed_audio_ms()
            tail_unprocessed_ms = max(
                0, audio_duration_ms - last_processed_audio_ms
            )
        manifest = {
            "course_id": course_id,
            "source_path": source_path,
            "source_sha256": source_sha256,
            "audio_duration_ms": audio_duration_ms,
            "status": status,
            "last_processed_audio_ms": last_processed_audio_ms,
            "tail_unprocessed_ms": tail_unprocessed_ms,
            "asr_connection_count": asr_connection_count,
            "event_count": len(events),
            "processed_new_segments": processed_new_segments,
            "started_at": started_at,
            "ended_at": utc_now() if status in {"completed", "failed", "partial"} else None,
            "interruption_reason": interruption_reason,
            "error": None,
        }
        self.store.write_manifest(manifest)

    def run_fixture(
        self,
        fixture: FakeCourseFixture,
        max_new_segments: Optional[int] = None,
    ) -> RunResult:
        return self.run_stream(
            course_id=fixture.course_id,
            asr=FakeAsrAdapter(fixture),
            analyzer=FakeIntentAnalyzer(fixture),
            source_path=fixture.source_path,
            source_sha256=fixture.source_sha256,
            audio_duration_ms=fixture.audio_duration_ms,
            max_new_segments=max_new_segments,
        )

    def run_stream(
        self,
        course_id: str,
        asr,
        analyzer,
        source_path: str,
        source_sha256: str,
        audio_duration_ms: int,
        max_new_segments: Optional[int] = None,
    ) -> RunResult:
        self.store.set_state("status", "running")
        self.store.set_state("asr_connection_count", 1)
        self._write_manifest(
            course_id,
            source_path,
            source_sha256,
            audio_duration_ms,
            "running",
            0,
            asr_connection_count=getattr(asr, "connection_count", 1) or 1,
        )
        processed_new = 0

        for segment in asr.iter_segments():
            if self.store.is_processed(segment.segment_id):
                continue
            self.store.ingest_segment(segment)
            history: Sequence[TranscriptSegment] = self.store.recent_segments(8)
            decision = analyzer.analyze(segment, history)
            self.fsm.handle_segment(segment, decision)
            self.store.mark_processed(segment.segment_id)
            current = self.store.last_processed_audio_ms()
            self.store.set_state(
                "last_processed_audio_ms", max(current, segment.end_ms)
            )
            processed_new += 1
            self.store.write_checkpoint(status="running")

            if max_new_segments is not None and processed_new >= max_new_segments:
                self.store.set_state("status", "partial")
                self._write_manifest(
                    course_id,
                    source_path,
                    source_sha256,
                    audio_duration_ms,
                    "partial",
                    processed_new,
                    "segment_limit_reached",
                    asr_connection_count=getattr(asr, "connection_count", 1) or 1,
                )
                self.store.write_checkpoint(status="partial")
                return RunResult(
                    course_id=course_id,
                    status="partial",
                    processed_new_segments=processed_new,
                    event_count=self.store.count_events(),
                    manifest_path=str(self.store.manifest_path),
                )

        self.fsm.end_course(audio_duration_ms)
        self.store.set_state(
            "last_processed_audio_ms", audio_duration_ms
        )
        self.store.set_state("status", "completed")
        self._write_manifest(
            course_id,
            source_path,
            source_sha256,
            audio_duration_ms,
            "completed",
            processed_new,
            asr_connection_count=getattr(asr, "connection_count", 1) or 1,
        )
        self.store.write_checkpoint(status="completed")
        return RunResult(
            course_id=course_id,
            status="completed",
            processed_new_segments=processed_new,
            event_count=self.store.count_events(),
            manifest_path=str(self.store.manifest_path),
        )
