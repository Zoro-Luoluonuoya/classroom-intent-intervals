from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from classroom_intent import cli
from classroom_intent.batch import CourseJob
from classroom_intent.course_runner import (
    CourseRunResult,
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


if __name__ == "__main__":
    unittest.main()
