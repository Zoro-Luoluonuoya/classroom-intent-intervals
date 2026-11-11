from __future__ import annotations

import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from classroom_intent import cli
from classroom_intent.batch import CourseJob
from classroom_intent.course_runner import (
    CourseRunResult,
    TimedPackets,
    TimingAsr,
    _write_terminal_manifest,
    run_course_job,
)
from classroom_intent.fsm import EventStateMachine
from classroom_intent.models import (
    ACTION_CANDIDATE,
    AnalysisDecision,
    TranscriptSegment,
)
from classroom_intent.store import CourseStore


class TimedPacketsTests(unittest.TestCase):
    def test_maps_audio_end_to_actual_send_wall_time(self) -> None:
        class Inner:
            def iter_packets(self, start_ms=0):
                for end_ms in (200, 400, 600):
                    yield type("Packet", (), {"end_ms": end_ms})()

        clock_values = iter((0.1, 0.2, 0.3))
        timed = TimedPackets(Inner(), started_at=0.0, clock=lambda: next(clock_values))
        list(timed.iter_packets())
        self.assertEqual(timed.wall_ms_for(150), 100)
        self.assertEqual(timed.wall_ms_for(400), 200)
        self.assertEqual(timed.wall_ms_for(999), 300)

    def test_empty_timeline_returns_none(self) -> None:
        timed = TimedPackets(type("Inner", (), {"iter_packets": lambda self, start_ms=0: iter(())})(), started_at=0.0)
        self.assertIsNone(timed.wall_ms_for(100))


class TimingAsrTests(unittest.TestCase):
    def test_arrival_is_keyed_by_segment_and_revision_end(self) -> None:
        first = TranscriptSegment(
            course_id="timed-course",
            voice_id="v1",
            index=4,
            start_ms=34120,
            end_ms=34620,
            text="那我们",
            stable=False,
        )
        second = TranscriptSegment(
            course_id="timed-course",
            voice_id="v1",
            index=4,
            start_ms=34120,
            end_ms=39420,
            text="那我们前面学的这四条运算定义当中你发现有什么",
            stable=False,
        )

        class Inner:
            def iter_segments(self):
                yield first
                yield second

        with mock.patch(
            "classroom_intent.course_runner.time.monotonic",
            side_effect=(35.72, 40.40),
        ):
            timed = TimingAsr(Inner(), started_at=0.0)
            list(timed.iter_segments())

        self.assertEqual(timed.arrival_for(first.segment_id, 34620), 35720)
        self.assertEqual(timed.arrival_for(second.segment_id, 39420), 40400)

    def test_single_revision_keeps_previous_behavior(self) -> None:
        segment = TranscriptSegment(
            course_id="timed-course",
            voice_id="v1",
            index=0,
            start_ms=0,
            end_ms=1000,
            text="谁来回答？",
            stable=True,
        )

        class Inner:
            def iter_segments(self):
                yield segment

        with mock.patch(
            "classroom_intent.course_runner.time.monotonic",
            return_value=1.234,
        ):
            timed = TimingAsr(Inner(), started_at=0.0)
            list(timed.iter_segments())

        self.assertEqual(timed.arrival_for(segment.segment_id, 1000), 1234)
        self.assertIsNone(timed.arrival_for(segment.segment_id, 2000))


class CourseRunnerTests(unittest.TestCase):
    def test_missing_audio_returns_failed_instead_of_raising(self) -> None:
        with tempfile.TemporaryDirectory() as root:
            job = CourseJob(
                course_id="missing",
                audio_path="/tmp/definitely-not-here.mp4",
                audio_duration_ms=1000,
                seq="999",
            )
            result = run_course_job(job, Path(root), analyzer_name="none")
        self.assertEqual(result.status, "failed")
        self.assertIn("音频不存在", result.error)
        self.assertEqual(result.event_count, 0)

    def test_batch_cli_runs_worker_and_writes_manifest(self) -> None:
        with tempfile.TemporaryDirectory() as root:
            raw = Path(root) / "raw"
            raw.mkdir()
            (raw / "a.mp4").write_bytes(b"placeholder")
            index = raw / "audio_index.csv"
            index.write_text(
                "序号,文件名,课程ID,时长秒,大小MB,MD5\n001,a.mp4,cid-a,60,0.1,x\n",
                encoding="utf-8-sig",
            )
            run_root = Path(root) / "runs"

            def fake_run(job, **kwargs):
                return CourseRunResult(
                    course_id=job.course_id,
                    status="completed",
                    event_count=2,
                    elapsed_ms=123,
                )

            with mock.patch.object(cli, "run_course_job", side_effect=fake_run):
                code = cli.main(
                    [
                        "batch",
                        "--index",
                        str(index),
                        "--raw-dir",
                        str(raw),
                        "--run-root",
                        str(run_root),
                        "--concurrency",
                        "1",
                    ]
                )

            payload = json.loads(
                (run_root / "batch_manifest.json").read_text(encoding="utf-8")
            )
        self.assertEqual(code, 0)
        self.assertEqual(payload["completed"], 1)
        self.assertEqual(payload["outcomes"][0]["event_count"], 2)

    def test_failed_manifest_keeps_events_and_processed_watermark(self) -> None:
        with tempfile.TemporaryDirectory() as root:
            store = CourseStore(Path(root), "failed-course")
            job = CourseJob(
                course_id="failed-course",
                audio_path="audio.mp4",
                audio_duration_ms=10_000,
                seq="999",
            )
            try:
                segment = TranscriptSegment(
                    course_id=job.course_id,
                    voice_id="v1",
                    index=0,
                    start_ms=1_000,
                    end_ms=2_000,
                    text="谁来回答？",
                )
                EventStateMachine(store=store).handle_segment(
                    segment,
                    AnalysisDecision(
                        action=ACTION_CANDIDATE,
                        intent_types=("invite_answer_unspecified",),
                        confidence=0.9,
                    ),
                )
                store.set_state("last_processed_audio_ms", segment.end_ms)
                _write_terminal_manifest(
                    store,
                    job,
                    Path(job.audio_path),
                    job.audio_duration_ms,
                    job.audio_duration_ms,
                    "failed",
                    "network down",
                    [],
                )
                manifest = store.load_manifest()
            finally:
                store.close()

        assert manifest is not None
        self.assertEqual(manifest["event_count"], 1)
        self.assertEqual(manifest["last_processed_audio_ms"], 2_000)
        self.assertEqual(manifest["tail_unprocessed_ms"], 8_000)

    def test_event_timing_splits_asr_queue_model_and_total(self) -> None:
        class FakeAsr:
            connection_count = 1

            def iter_segments(self):
                time.sleep(0.05)
                yield TranscriptSegment(
                    course_id="timed-course",
                    voice_id="v1",
                    index=0,
                    start_ms=0,
                    end_ms=1,
                    text="谁来回答？",
                    stable=True,
                )

        class FakeAnalyzer:
            model_version = "test-model"
            prompt_version = "test-prompt"
            stats = {"calls": 1}

            def __init__(self) -> None:
                self.last_timing = {}

            def analyze(self, segment, history):
                started = time.monotonic()
                time.sleep(0.01)
                finished = time.monotonic()
                self.last_timing[segment.segment_id] = {
                    "started_monotonic": started,
                    "finished_monotonic": finished,
                    "elapsed_ms": int((finished - started) * 1000),
                }
                return AnalysisDecision(
                    action=ACTION_CANDIDATE,
                    intent_types=("invite_answer_unspecified",),
                    confidence=0.9,
                )

            def close(self) -> None:
                pass

        with tempfile.TemporaryDirectory() as root:
            audio = Path(root) / "audio.mp4"
            audio.write_bytes(b"not-real-audio")
            job = CourseJob(
                course_id="timed-course",
                audio_path=str(audio),
                audio_duration_ms=10_000,
                seq="999",
            )
            with mock.patch(
                "classroom_intent.course_runner._pcm_cache",
                return_value=Path(root) / "audio.pcm",
            ), mock.patch(
                "classroom_intent.course_runner.make_asr_adapter",
                return_value=FakeAsr(),
            ), mock.patch(
                "classroom_intent.course_runner._build_analyzer",
                return_value=(FakeAnalyzer(), "test-model", "test-prompt"),
            ):
                result = run_course_job(job, Path(root) / "runs", analyzer_name="fake")

        self.assertEqual(result.status, "completed")
        self.assertEqual(len(result.event_timings), 1)
        timing = result.event_timings[0]
        for key in (
            "asr_ready_wall_ms",
            "asr_latency_ms",
            "queue_wait_ms",
            "model_latency_ms",
            "post_analysis_ms",
            "total_latency_ms",
        ):
            self.assertIn(key, timing)
        split_total = (
            timing["asr_latency_ms"]
            + timing["queue_wait_ms"]
            + timing["model_latency_ms"]
            + timing["post_analysis_ms"]
        )
        self.assertLessEqual(abs(split_total - timing["total_latency_ms"]), 2)

    def test_latency_split_ignores_time_before_evidence_end(self) -> None:
        asr_ready_wall_ms = 1_000
        evidence_end_ms = 5_000
        analyze_started_wall_ms = 6_000
        analyze_finished_wall_ms = 7_500
        output_wall_ms = 7_510

        asr_latency = max(0, asr_ready_wall_ms - evidence_end_ms)
        queue_wait = max(
            0,
            analyze_started_wall_ms - max(asr_ready_wall_ms, evidence_end_ms),
        )
        model_latency = analyze_finished_wall_ms - analyze_started_wall_ms
        post_analysis = output_wall_ms - analyze_finished_wall_ms

        self.assertEqual(asr_latency + queue_wait, output_wall_ms - evidence_end_ms - model_latency - post_analysis)
        self.assertEqual(
            asr_latency + queue_wait + model_latency + post_analysis,
            output_wall_ms - evidence_end_ms,
        )


if __name__ == "__main__":
    unittest.main()
