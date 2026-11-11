"""单课程真实运行：音频 → PCM → 流式 ASR → 意图分析 → 事件与 manifest。

供 ``scripts/run_course.py`` 和批处理 worker 共用，保证两条入口的行为一致。
"""

from __future__ import annotations

import bisect
import json
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterable, Mapping, Optional

from .adapters import make_asr_adapter
from .asr import AsrConfig, AudioPacket, FilePacketSource, load_env_file
from .audio_decode import decode_to_pcm16
from .audio_qc import file_md5, inspect_media
from .batch import CourseJob
from .models import ACTION_NONE, AnalysisDecision, Event, RunConfig
from .nlp import PlatformNlpAnalyzer
from .pipeline import Pipeline
from .rules import RuleIntentAnalyzer
from .store import CourseStore


ROOT = Path(__file__).resolve().parent.parent
_PCM_LOCK = threading.Lock()


class LimitedPackets:
    """把音频源截断到本次运行上限。"""

    def __init__(self, inner, limit_ms: int) -> None:
        self.inner = inner
        self.limit_ms = limit_ms

    def iter_packets(self, start_ms: int = 0) -> Iterable[AudioPacket]:
        for packet in self.inner.iter_packets(start_ms):
            if packet.start_ms >= self.limit_ms:
                return
            if packet.end_ms > self.limit_ms:
                keep = max(1, (self.limit_ms - packet.start_ms) * 32)
                packet = AudioPacket(packet.data[:keep], packet.start_ms, self.limit_ms)
            yield packet


class TimedPackets:
    """记录每个音频包实际发出的墙钟时间。

    ASR 发送器允许 1 秒内最多 3 秒音频，因此音频时间轴可能领先于墙钟。
    事件延迟必须用“包实际发出时间”作为 ASR 的起点，而不是直接用音频
    ``end_ms``，否则会出现 ASR 在音频结束前返回的负延迟假象。
    """

    def __init__(self, inner, started_at: float, clock=time.monotonic) -> None:
        self.inner = inner
        self.started_at = started_at
        self._clock = clock
        self._ends: list[int] = []
        self._walls: list[int] = []

    def iter_packets(self, start_ms: int = 0):
        for packet in self.inner.iter_packets(start_ms):
            wall_ms = int((self._clock() - self.started_at) * 1000)
            self._ends.append(int(packet.end_ms))
            self._walls.append(wall_ms)
            yield packet

    def wall_ms_for(self, audio_ms: int) -> Optional[int]:
        if not self._ends:
            return None
        index = bisect.bisect_left(self._ends, int(audio_ms))
        if index >= len(self._ends):
            index = len(self._ends) - 1
        return self._walls[index]


class NullAnalyzer:
    def analyze(self, segment, history) -> AnalysisDecision:
        return AnalysisDecision(action=ACTION_NONE)


class TimingAsr:
    """记录首个候选/终稿的音频时间与墙钟时间。"""

    def __init__(self, inner, started_at: float) -> None:
        self.inner = inner
        self.started_at = started_at
        self.first_partial_audio_ms: Optional[int] = None
        self.first_partial_wall_ms: Optional[int] = None
        self.first_stable_audio_ms: Optional[int] = None
        self.first_stable_wall_ms: Optional[int] = None
        self.partial_count = 0
        self.stable_count = 0
        self.segment_arrival_wall_ms: dict[tuple[str, int], int] = {}

    @property
    def connection_count(self) -> int:
        return int(getattr(self.inner, "connection_count", 1) or 1)

    def iter_segments(self):
        for segment in self.inner.iter_segments():
            wall_ms = int((time.monotonic() - self.started_at) * 1000)
            key = (segment.segment_id, int(segment.end_ms))
            self.segment_arrival_wall_ms.setdefault(key, wall_ms)
            if segment.stable:
                self.stable_count += 1
                if self.first_stable_audio_ms is None:
                    self.first_stable_audio_ms = segment.end_ms
                    self.first_stable_wall_ms = wall_ms
            else:
                self.partial_count += 1
                if self.first_partial_audio_ms is None:
                    self.first_partial_audio_ms = segment.end_ms
                    self.first_partial_wall_ms = wall_ms
            yield segment

    def arrival_for(
        self, segment_id: str, end_ms: int, default: Optional[int] = None
    ) -> Optional[int]:
        return self.segment_arrival_wall_ms.get((segment_id, int(end_ms)), default)


@dataclass
class CourseRunResult:
    course_id: str
    status: str
    event_count: int = 0
    elapsed_ms: int = 0
    error: str = ""
    manifest_path: str = ""
    run_limit_ms: int = 0
    source_duration_ms: int = 0
    processed_new_segments: int = 0
    revised_segments: int = 0
    first_result_latency_ms: Optional[int] = None
    analyzer: str = ""
    nlp_calls: Optional[int] = None
    nlp_cache_hits: Optional[int] = None
    timing: dict = field(default_factory=dict)
    event_timings: list = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "type": "run_summary",
            "course_id": self.course_id,
            "status": self.status,
            "processed_new_segments": self.processed_new_segments,
            "revised_segments": self.revised_segments,
            "event_count": self.event_count,
            "run_limit_ms": self.run_limit_ms,
            "first_partial_audio_ms": self.timing.get("first_partial_audio_ms"),
            "first_stable_audio_ms": self.timing.get("first_stable_audio_ms"),
            "partial_count": self.timing.get("partial_count"),
            "stable_count": self.timing.get("stable_count"),
            "first_event_evidence_end_ms": (
                self.event_timings[0]["evidence_end_ms"] if self.event_timings else None
            ),
            "first_result_latency_ms": self.first_result_latency_ms,
            "analyzer": self.analyzer,
            "nlp_calls": self.nlp_calls,
            "nlp_cache_hits": self.nlp_cache_hits,
            "manifest_path": self.manifest_path,
            "elapsed_ms": self.elapsed_ms,
            "error": self.error,
        }


def _build_analyzer(name: str, env: Mapping[str, str]):
    if name == "nlp":
        analyzer = PlatformNlpAnalyzer.from_env(env)
        return analyzer, f"nlp:{analyzer.model}", analyzer.prompt_version
    if name == "rule":
        return RuleIntentAnalyzer(), "rule-v1", "rule-v1"
    if name == "none":
        return NullAnalyzer(), "none", "none"
    raise ValueError(f"未知 analyzer：{name}")


def _pcm_cache(
    run_root: Path, label: str, audio: Path, source_duration_ms: int
) -> Path:
    target = run_root / "_pcm" / f"{label}.pcm"
    expected = max(1, int(source_duration_ms * 32))
    with _PCM_LOCK:
        if target.exists() and abs(target.stat().st_size - expected) <= 32_000 * 2:
            return target
        return decode_to_pcm16(audio, target)


def run_course_job(
    job: CourseJob,
    run_root: Path,
    analyzer_name: str = "nlp",
    speed: float = 1.0,
    max_duration_ms: int = 0,
    quiet: bool = True,
    emit: Optional[Callable[[str, Event], None]] = None,
    env: Optional[Mapping[str, str]] = None,
) -> CourseRunResult:
    """运行一节课程；单课失败不抛出，而是返回 ``status=failed`` 的结果。"""

    started = time.monotonic()
    audio = Path(job.audio_path)
    run_root = Path(run_root)
    store: Optional[CourseStore] = None
    analyzer = None
    event_timings: list = []
    source_duration_ms = int(job.audio_duration_ms or 0)
    run_limit_ms = 0

    def elapsed_ms() -> int:
        return int((time.monotonic() - started) * 1000)

    try:
        if not audio.exists():
            raise ValueError(f"音频不存在：{audio}")
        if source_duration_ms <= 0:
            duration_s = float(inspect_media(audio).get("duration_s", 0) or 0)
            source_duration_ms = int(round(duration_s * 1000))
        if source_duration_ms <= 0:
            raise ValueError("无法确定音频时长")

        run_limit_ms = min(
            source_duration_ms,
            max_duration_ms if max_duration_ms > 0 else source_duration_ms,
        )
        label = job.seq or job.course_id[:12]
        store = CourseStore(run_root, job.course_id)
        pcm_path = _pcm_cache(run_root, label, audio, source_duration_ms)

        resolved_env = dict(env or load_env_file(ROOT / ".env"))
        resolved_env["SEEWO_ASR_SPEED"] = str(speed)
        config = AsrConfig.from_env(resolved_env)
        packets = TimedPackets(
            LimitedPackets(
                FilePacketSource(
                    path=pcm_path,
                    audio_duration_ms=source_duration_ms,
                    packet_ms=config.packet_ms,
                    sample_rate=config.sample_rate,
                    pcm_s16le=True,
                ),
                run_limit_ms,
            ),
            started,
        )
        adapter = make_asr_adapter(job.course_id, packets, resolved_env)
        analyzer, model_version, prompt_version = _build_analyzer(
            analyzer_name, resolved_env
        )
        timed = TimingAsr(adapter, started)

        def emit_event(event_type: str, event: Event) -> None:
            if event_type == "event_open":
                wall_ms = elapsed_ms()
                evidence_item = max(
                    event.evidence, key=lambda item: int(item.end_ms)
                )
                evidence_end_ms = int(evidence_item.end_ms)
                evidence_segment_id = evidence_item.segment_id
                asr_ready_wall_ms = timed.arrival_for(
                    evidence_segment_id, evidence_end_ms, wall_ms
                )
                nominal_audio_end_wall_ms = int(
                    evidence_end_ms / max(speed, 1e-9)
                )
                audio_end_wall_ms = packets.wall_ms_for(evidence_end_ms)
                if audio_end_wall_ms is None:
                    audio_end_wall_ms = nominal_audio_end_wall_ms
                timing_row = {
                    "event_id": event.event_id,
                    "evidence_end_ms": evidence_end_ms,
                    "asr_ready_wall_ms": asr_ready_wall_ms,
                    "output_wall_ms": wall_ms,
                    # 旧口径：以 1 倍速名义播放位置为起点，保留用于与历史结果对比。
                    "asr_latency_ms": max(0, asr_ready_wall_ms - nominal_audio_end_wall_ms),
                    "total_latency_ms": max(0, wall_ms - nominal_audio_end_wall_ms),
                    # 兼容旧评估脚本；新脚本应优先读 total_latency_ms。
                    "latency_ms": max(0, wall_ms - nominal_audio_end_wall_ms),
                    # 新分项：以包实际发出时间为 ASR 起点，避免发送器提前导致 0 延迟。
                    "nominal_audio_end_wall_ms": nominal_audio_end_wall_ms,
                    "audio_end_wall_ms": audio_end_wall_ms,
                    "send_ahead_ms": max(
                        0, nominal_audio_end_wall_ms - audio_end_wall_ms
                    ),
                    "asr_latency_from_send_ms": max(
                        0, asr_ready_wall_ms - audio_end_wall_ms
                    ),
                    "total_latency_from_send_ms": max(
                        0, wall_ms - audio_end_wall_ms
                    ),
                }
                analyzer_timing = getattr(analyzer, "last_timing", {}).get(
                    evidence_segment_id
                )
                if analyzer_timing:
                    analyze_started_wall_ms = max(
                        0,
                        int(
                            (analyzer_timing["started_monotonic"] - timed.started_at)
                            * 1000
                        ),
                    )
                    analyze_finished_wall_ms = max(
                        0,
                        int(
                            (analyzer_timing["finished_monotonic"] - timed.started_at)
                            * 1000
                        ),
                    )
                    timing_row.update(
                        {
                            "analyze_started_wall_ms": analyze_started_wall_ms,
                            "analyze_finished_wall_ms": analyze_finished_wall_ms,
                            "queue_wait_ms": max(
                                0,
                                analyze_started_wall_ms
                                - max(asr_ready_wall_ms, evidence_end_ms),
                            ),
                            "model_latency_ms": max(
                                0, analyze_finished_wall_ms - analyze_started_wall_ms
                            ),
                            "post_analysis_ms": max(
                                0, wall_ms - analyze_finished_wall_ms
                            ),
                        }
                    )
                event_timings.append(timing_row)
            if emit is not None:
                emit(event_type, event)
            elif not quiet:
                print(
                    json.dumps(
                        {"type": event_type, "event": event.to_dict()},
                        ensure_ascii=False,
                    ),
                    flush=True,
                )

        pipeline = Pipeline(
            store=store,
            config=RunConfig(
                model_version=model_version, prompt_version=prompt_version
            ),
            emit=emit_event,
        )
        result = pipeline.run_stream(
            course_id=job.course_id,
            asr=timed,
            analyzer=analyzer,
            source_path=str(audio),
            source_sha256=file_md5(audio),
            audio_duration_ms=run_limit_ms,
        )
        timing = {
            "first_partial_audio_ms": timed.first_partial_audio_ms,
            "first_partial_wall_ms": timed.first_partial_wall_ms,
            "first_stable_audio_ms": timed.first_stable_audio_ms,
            "first_stable_wall_ms": timed.first_stable_wall_ms,
            "partial_count": timed.partial_count,
            "stable_count": timed.stable_count,
            "wall_ms": elapsed_ms(),
        }
        manifest = store.load_manifest() or {}
        manifest.update(
            {
                "source_audio_duration_ms": source_duration_ms,
                "run_limit_ms": run_limit_ms,
                "seq": job.seq,
                "source_filename": audio.name,
                "timing": timing,
                "event_timings": event_timings,
                "first_result_latency_ms": (
                    event_timings[0]["latency_ms"] if event_timings else None
                ),
                "analyzer": analyzer_name,
                "analyzer_stats": dict(getattr(analyzer, "stats", {})),
                "pipeline_stats": dict(getattr(pipeline, "runtime_stats", {})),
            }
        )
        store.write_manifest(manifest)
        stats = dict(getattr(analyzer, "stats", {}))
        return CourseRunResult(
            course_id=job.course_id,
            status=result.status,
            event_count=result.event_count,
            elapsed_ms=elapsed_ms(),
            manifest_path=result.manifest_path,
            run_limit_ms=run_limit_ms,
            source_duration_ms=source_duration_ms,
            processed_new_segments=result.processed_new_segments,
            revised_segments=result.revised_segments,
            first_result_latency_ms=(
                event_timings[0]["latency_ms"] if event_timings else None
            ),
            analyzer=analyzer_name,
            nlp_calls=stats.get("calls"),
            nlp_cache_hits=stats.get("cache_hits"),
            timing=timing,
            event_timings=event_timings,
        )
    except KeyboardInterrupt:
        if store is not None:
            _write_terminal_manifest(
                store,
                job,
                audio,
                source_duration_ms,
                run_limit_ms,
                "partial",
                "keyboard_interrupt",
                event_timings,
            )
        raise
    except Exception as exc:
        error = f"{type(exc).__name__}: {exc}"
        if store is not None:
            _write_terminal_manifest(
                store,
                job,
                audio,
                source_duration_ms,
                run_limit_ms,
                "failed",
                error,
                event_timings,
            )
            store.append_error({"stage": "run_course_job", "error": error})
            try:
                store.set_state("status", "failed")
                store.write_checkpoint(status="failed")
            except Exception:
                pass
        return CourseRunResult(
            course_id=job.course_id,
            status="failed",
            elapsed_ms=elapsed_ms(),
            error=error,
            manifest_path=str(store.manifest_path) if store is not None else "",
            run_limit_ms=run_limit_ms,
            source_duration_ms=source_duration_ms,
            analyzer=analyzer_name,
            timing={},
            event_timings=event_timings,
        )
    finally:
        if store is not None:
            try:
                store.export_segments()
            except Exception:
                pass
        if analyzer is not None and hasattr(analyzer, "close"):
            try:
                analyzer.close()
            except Exception:
                pass
        if store is not None:
            try:
                store.close()
            except Exception:
                pass


def _write_terminal_manifest(
    store: CourseStore,
    job: CourseJob,
    audio: Path,
    source_duration_ms: int,
    run_limit_ms: int,
    status: str,
    reason: str,
    event_timings: list,
) -> None:
    events = store.list_events()
    last_processed_audio_ms = store.last_processed_audio_ms()
    manifest = store.load_manifest() or {
        "course_id": job.course_id,
        "source_path": str(audio),
    }
    manifest.update(
        {
            "status": status,
            "interruption_reason": reason if status == "partial" else None,
            "error": reason if status == "failed" else None,
            "run_limit_ms": run_limit_ms,
            "source_audio_duration_ms": source_duration_ms,
            "last_processed_audio_ms": last_processed_audio_ms,
            "tail_unprocessed_ms": max(0, run_limit_ms - last_processed_audio_ms),
            "event_count": len(events),
            "seq": job.seq,
            "source_filename": audio.name,
            "event_timings": event_timings,
        }
    )
    store.write_manifest(manifest)
