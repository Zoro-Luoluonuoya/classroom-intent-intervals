from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from classroom_intent import cli
from classroom_intent.batch import CourseJob
from classroom_intent.course_runner import CourseRunResult, run_course_job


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


if __name__ == "__main__":
    unittest.main()
