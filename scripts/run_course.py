#!/usr/bin/env python3
"""真实音频 → PCM → 希沃流式 ASR → 规则基线 → 事件与 manifest。

用法：
    python3 scripts/run_course.py --seq 001 --max-duration-ms 300000
    python3 scripts/run_course.py --audio data/raw/001_0aa4115f.mp4 \
        --course-id 0aa4115fc0c7487080afd5a47c979363 --max-duration-ms 180000
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Iterable, Optional

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from classroom_intent.adapters import make_asr_adapter  # noqa: E402
from classroom_intent.asr import AudioPacket, AsrConfig, FilePacketSource, load_env_file  # noqa: E402
from classroom_intent.audio_decode import DecodeError, decode_to_pcm16  # noqa: E402
from classroom_intent.audio_qc import file_md5, inspect_media, parse_audio_index  # noqa: E402
from classroom_intent.models import ACTION_NONE, AnalysisDecision, RunConfig  # noqa: E402
from classroom_intent.nlp import PlatformNlpAnalyzer  # noqa: E402
from classroom_intent.pipeline import Pipeline  # noqa: E402
from classroom_intent.rules import RuleIntentAnalyzer  # noqa: E402
from classroom_intent.store import CourseStore  # noqa: E402


class LimitedPackets:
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


class NullAnalyzer:
    def analyze(self, segment, history) -> AnalysisDecision:
        return AnalysisDecision(action=ACTION_NONE)


class TimingAsr:
    def __init__(self, inner, started_at: float) -> None:
        self.inner = inner
        self.started_at = started_at
        self.first_partial_audio_ms: Optional[int] = None
        self.first_partial_wall_ms: Optional[int] = None
        self.first_stable_audio_ms: Optional[int] = None
        self.first_stable_wall_ms: Optional[int] = None
        self.partial_count = 0
        self.stable_count = 0

    @property
    def connection_count(self) -> int:
        return int(getattr(self.inner, "connection_count", 1) or 1)

    def iter_segments(self):
        for segment in self.inner.iter_segments():
            wall_ms = int((time.monotonic() - self.started_at) * 1000)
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


def _resolve_job(args):
    index = {row.seq: row for row in parse_audio_index(ROOT / "data/raw/audio_index.csv")}
    row = index.get(args.seq) if args.seq else None
    if args.audio:
        audio = Path(args.audio)
        course_id = args.course_id or (row.course_id if row else audio.stem)
        source_duration_ms = int(round((row.duration_s if row else 0) * 1000))
    elif row is not None:
        audio = ROOT / "data/raw" / row.filename
        course_id = args.course_id or row.course_id
        source_duration_ms = int(round(row.duration_s * 1000))
    else:
        raise ValueError("必须提供 --audio，或用 --seq 指定 audio_index.csv 中的课程")
    if not audio.exists():
        raise ValueError(f"音频不存在：{audio}")
    if source_duration_ms <= 0:
        duration_s = float(inspect_media(audio).get("duration_s", 0) or 0)
        source_duration_ms = int(round(duration_s * 1000))
    return audio, course_id, source_duration_ms, row


def _pcm_cache(run_root: Path, label: str, audio: Path, source_duration_ms: int) -> Path:
    target = run_root / "_pcm" / f"{label}.pcm"
    expected = max(1, int(source_duration_ms * 32))
    if target.exists() and abs(target.stat().st_size - expected) <= 32_000 * 2:
        return target
    return decode_to_pcm16(audio, target)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="真实课程端到端运行")
    parser.add_argument("--seq", default="", help="audio_index.csv 序号，如 001")
    parser.add_argument("--audio", default="", help="原始音频路径；与 --seq 二选一")
    parser.add_argument("--course-id", default="", help="课程标识，默认取索引中的课程ID")
    parser.add_argument("--run-root", default="data/runs", help="运行结果根目录")
    parser.add_argument("--max-duration-ms", type=int, default=0, help="只跑前 N 毫秒，0 为整课")
    parser.add_argument("--speed", type=float, default=1.0, help="回放倍率；实时性验收必须 1.0")
    parser.add_argument(
        "--analyzer",
        choices=("nlp", "rule", "none"),
        default="nlp",
        help="nlp=规则门控+平台 NLP+缓存；rule=仅规则；none=只出片段",
    )
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args(argv)

    try:
        audio, course_id, source_duration_ms, row = _resolve_job(args)
    except (ValueError, OSError) as exc:
        print(f"[错误] {exc}", file=sys.stderr)
        return 2
    if source_duration_ms <= 0:
        print("[错误] 无法确定音频时长，请检查 audio_index.csv", file=sys.stderr)
        return 2
    run_limit_ms = min(
        source_duration_ms,
        args.max_duration_ms if args.max_duration_ms > 0 else source_duration_ms,
    )
    run_root = Path(args.run_root)
    label = row.seq if row is not None else course_id[:12]
    pcm_path = _pcm_cache(run_root, label, audio, source_duration_ms)

    env = dict(load_env_file(ROOT / ".env"))
    env["SEEWO_ASR_SPEED"] = str(args.speed)
    config = AsrConfig.from_env(env)
    packets = LimitedPackets(
        FilePacketSource(
            path=pcm_path,
            audio_duration_ms=source_duration_ms,
            packet_ms=config.packet_ms,
            sample_rate=config.sample_rate,
            pcm_s16le=True,
        ),
        run_limit_ms,
    )
    adapter = make_asr_adapter(course_id, packets, env)
    if args.analyzer == "nlp":
        try:
            analyzer = PlatformNlpAnalyzer.from_env(env)
        except Exception as exc:
            print(f"[错误] 平台 NLP 初始化失败：{exc}", file=sys.stderr)
            return 2
        model_version = f"nlp:{analyzer.model}"
        prompt_version = analyzer.prompt_version
    elif args.analyzer == "rule":
        analyzer = RuleIntentAnalyzer()
        model_version = "rule-v1"
        prompt_version = "rule-v1"
    else:
        analyzer = NullAnalyzer()
        model_version = "none"
        prompt_version = "none"

    started = time.monotonic()
    timed = TimingAsr(adapter, started)
    store = CourseStore(run_root, course_id)
    event_timings = []

    def emit(event_type: str, event) -> None:
        if event_type == "event_open":
            wall_ms = int((time.monotonic() - started) * 1000)
            evidence_end_ms = max(item.end_ms for item in event.evidence)
            event_timings.append(
                {
                    "event_id": event.event_id,
                    "evidence_end_ms": evidence_end_ms,
                    "output_wall_ms": wall_ms,
                    "latency_ms": max(0, wall_ms - evidence_end_ms),
                }
            )
        if not args.quiet:
            print(
                json.dumps({"type": event_type, "event": event.to_dict()}, ensure_ascii=False),
                flush=True,
            )

    try:
        pipeline = Pipeline(
            store=store,
            config=RunConfig(
                model_version=model_version, prompt_version=prompt_version
            ),
            emit=emit,
        )
        result = pipeline.run_stream(
            course_id=course_id,
            asr=timed,
            analyzer=analyzer,
            source_path=str(audio),
            source_sha256=file_md5(audio),
            audio_duration_ms=run_limit_ms,
        )
        manifest = store.load_manifest() or {}
        manifest.update(
            {
                "source_audio_duration_ms": source_duration_ms,
                "run_limit_ms": run_limit_ms,
                "seq": row.seq if row is not None else "",
                "source_filename": audio.name,
                "timing": {
                    "first_partial_audio_ms": timed.first_partial_audio_ms,
                    "first_partial_wall_ms": timed.first_partial_wall_ms,
                    "first_stable_audio_ms": timed.first_stable_audio_ms,
                    "first_stable_wall_ms": timed.first_stable_wall_ms,
                    "partial_count": timed.partial_count,
                    "stable_count": timed.stable_count,
                    "wall_ms": int((time.monotonic() - started) * 1000),
                },
                "event_timings": event_timings,
                "analyzer": args.analyzer,
                "analyzer_stats": dict(getattr(analyzer, "stats", {})),
            }
        )
        store.write_manifest(manifest)
        summary = {
            "type": "run_summary",
            "course_id": course_id,
            "status": result.status,
            "processed_new_segments": result.processed_new_segments,
            "revised_segments": result.revised_segments,
            "event_count": result.event_count,
            "run_limit_ms": run_limit_ms,
            "first_partial_audio_ms": timed.first_partial_audio_ms,
            "first_stable_audio_ms": timed.first_stable_audio_ms,
            "partial_count": timed.partial_count,
            "stable_count": timed.stable_count,
            "first_event_evidence_end_ms": (
                event_timings[0]["evidence_end_ms"] if event_timings else None
            ),
            "first_result_latency_ms": (
                event_timings[0]["latency_ms"] if event_timings else None
            ),
            "analyzer": args.analyzer,
            "nlp_calls": getattr(analyzer, "stats", {}).get("calls"),
            "nlp_cache_hits": getattr(analyzer, "stats", {}).get("cache_hits"),
            "manifest_path": result.manifest_path,
        }
        print(json.dumps(summary, ensure_ascii=False), flush=True)
        return 0
    except KeyboardInterrupt:
        store.append_error({"stage": "run_course", "error": "KeyboardInterrupt"})
        manifest = store.load_manifest() or {"course_id": course_id, "source_path": str(audio)}
        manifest.update(
            {
                "status": "partial",
                "interruption_reason": "keyboard_interrupt",
                "event_timings": event_timings,
            }
        )
        store.write_manifest(manifest)
        store.write_checkpoint(status="partial")
        print("[中断] 已保留检查点，可用同一 course-id 继续", file=sys.stderr)
        return 130
    except Exception as exc:
        store.append_error(
            {"stage": "run_course", "error": f"{type(exc).__name__}: {exc}"}
        )
        manifest = store.load_manifest() or {"course_id": course_id, "source_path": str(audio)}
        manifest.update(
            {
                "status": "failed",
                "error": f"{type(exc).__name__}: {exc}",
                "event_timings": event_timings,
            }
        )
        store.write_manifest(manifest)
        store.set_state("status", "failed")
        store.write_checkpoint(status="failed")
        print(f"[失败] {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    finally:
        try:
            store.export_segments()
        except Exception:
            pass
        if hasattr(analyzer, "close"):
            try:
                analyzer.close()
            except Exception:
                pass
        store.close()


if __name__ == "__main__":
    sys.exit(main())
