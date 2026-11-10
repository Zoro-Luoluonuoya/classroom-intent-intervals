from __future__ import annotations

import queue
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterator, Optional, Sequence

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
    revised_segments: int = 0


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
        self.runtime_stats: dict[str, int] = {
            "asr_queue_size": 0,
            "max_pending_segments": 0,
            "pending_segments_at_end": 0,
        }

    def _iter_asr_decoupled(self, asr, max_pending: int = 128) -> Iterator[TranscriptSegment]:
        """在后台持续消费 ASR，避免模型分析反压 WebSocket 发送链路。

        ASR 线程只负责发包、收包和产出片段，不接触 CourseStore/SQLite；调用线程
        仍按原顺序串行分析并写状态，因此无需改动存储层线程模型。队列有上限，
        正常课堂中稳定片段约每分钟一个，不会触发反压；上限同时用于暴露异常积压。
        """

        outbox: "queue.Queue[tuple[str, Any]]" = queue.Queue(maxsize=max_pending)
        stop = threading.Event()
        producer_error: list[BaseException] = []
        iterator = iter(asr.iter_segments())

        def produce() -> None:
            try:
                for segment in iterator:
                    while not stop.is_set():
                        try:
                            outbox.put(("segment", segment), timeout=0.1)
                            break
                        except queue.Full:
                            continue
                    if stop.is_set():
                        return
            except BaseException as exc:  # 原样交回调用线程处理
                producer_error.append(exc)
            finally:
                stop.set()
                close = getattr(iterator, "close", None)
                if close is not None:
                    try:
                        close()
                    except Exception:
                        pass
                try:
                    outbox.put(("done", None), timeout=0.5)
                except queue.Full:
                    pass

        thread = threading.Thread(target=produce, name="asr-producer", daemon=True)
        thread.start()
        try:
            while True:
                kind, payload = outbox.get()
                if kind == "done":
                    self.runtime_stats["asr_queue_size"] = outbox.qsize()
                    break
                self.runtime_stats["asr_queue_size"] = outbox.qsize()
                self.runtime_stats["max_pending_segments"] = max(
                    self.runtime_stats["max_pending_segments"], outbox.qsize()
                )
                yield payload
        finally:
            stop.set()
            thread.join(timeout=5.0)
            self.runtime_stats["pending_segments_at_end"] = outbox.qsize()
        if producer_error:
            raise producer_error[0]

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
        revised_segments: int = 0,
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
            "revised_segments": revised_segments,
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
        revised = 0

        for segment in self._iter_asr_decoupled(asr):
            existing = self.store.get_segment(segment.segment_id)
            if (
                existing is not None
                and self.store.is_processed(segment.segment_id)
                and existing.stable
                and existing.text == segment.text
                and existing.end_ms == segment.end_ms
                and existing.stable == segment.stable
            ):
                continue
            if existing is not None and existing.stable and not segment.stable:
                continue
            self.store.ingest_segment(segment)
            history: Sequence[TranscriptSegment] = self.store.recent_segments(8)
            decision = analyzer.analyze(segment, history)
            if existing is None or not self.store.is_processed(segment.segment_id):
                self.fsm.handle_segment(segment, decision)
                processed_new += 1
            else:
                self.fsm.revise_segment(segment, decision)
                revised += 1
            self.store.mark_processed(segment.segment_id)
            current = self.store.last_processed_audio_ms()
            self.store.set_state(
                "last_processed_audio_ms", max(current, segment.end_ms)
            )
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
                    revised_segments=revised,
                )
                self.store.write_checkpoint(status="partial")
                self.store.export_segments()
                return RunResult(
                    course_id=course_id,
                    status="partial",
                    processed_new_segments=processed_new,
                    event_count=self.store.count_events(),
                    manifest_path=str(self.store.manifest_path),
                    revised_segments=revised,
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
            revised_segments=revised,
        )
        self.store.write_checkpoint(status="completed")
        self.store.export_segments()
        return RunResult(
            course_id=course_id,
            status="completed",
            processed_new_segments=processed_new,
            event_count=self.store.count_events(),
            manifest_path=str(self.store.manifest_path),
            revised_segments=revised,
        )
