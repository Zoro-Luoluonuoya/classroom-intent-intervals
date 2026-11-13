from __future__ import annotations

import json
import tempfile
import threading
import time
import unittest
from pathlib import Path

from classroom_intent.batch import BatchRunner, CourseJob, CourseOutcome, load_jobs
from classroom_intent.store import _safe_course_dirname


def job(n: int) -> CourseJob:
    return CourseJob(course_id=f"course_{n}", audio_path=f"/tmp/{n}.mp4", audio_duration_ms=1000)


class BatchTests(unittest.TestCase):
    def test_runs_concurrently_and_collects_failures(self) -> None:
        active = 0
        max_active = 0
        lock = threading.Lock()

        def worker(item: CourseJob) -> CourseOutcome:
            nonlocal active, max_active
            with lock:
                active += 1
                max_active = max(max_active, active)
            time.sleep(0.05)
            with lock:
                active -= 1
            if item.course_id == "course_2":
                raise RuntimeError("asr down")
            return CourseOutcome(course_id=item.course_id, status="completed", event_count=3)

        with tempfile.TemporaryDirectory() as root:
            report = BatchRunner(
                run_root=Path(root),
                jobs=[job(1), job(2), job(3)],
                worker=worker,
                concurrency=2,
            ).run()
            payload = json.loads((Path(root) / "batch_manifest.json").read_text(encoding="utf-8"))

        self.assertGreaterEqual(max_active, 2)
        self.assertLessEqual(max_active, 2)
        self.assertEqual(report.count("completed"), 2)
        self.assertEqual(report.count("failed"), 1)
        self.assertEqual(payload["failed"], 1)
        self.assertEqual(len(payload["failures"]), 1)
        self.assertIn("asr down", payload["failures"][0]["error"])

    def test_resume_skips_completed_courses(self) -> None:
        with tempfile.TemporaryDirectory() as root:
            completed = Path(root) / _safe_course_dirname("course_1")
            completed.mkdir(parents=True)
            (completed / "manifest.json").write_text(
                json.dumps({"status": "completed"}), encoding="utf-8"
            )
            called = []

            def worker(item: CourseJob) -> CourseOutcome:
                called.append(item.course_id)
                return CourseOutcome(course_id=item.course_id, status="completed")

            report = BatchRunner(
                run_root=Path(root),
                jobs=[job(1), job(2)],
                worker=worker,
                concurrency=1,
                resume=True,
            ).run()

        self.assertEqual(called, ["course_2"])
        self.assertEqual(report.count("skipped"), 1)
        self.assertEqual(report.count("completed"), 1)

    def test_concurrency_is_bounded(self) -> None:
        with tempfile.TemporaryDirectory() as root:
            with self.assertRaises(ValueError):
                BatchRunner(Path(root), [job(1)], lambda item: CourseOutcome(item.course_id, "completed"), concurrency=9)

    def test_load_jobs_from_index(self) -> None:
        with tempfile.TemporaryDirectory() as root:
            index = Path(root) / "index.csv"
            index.write_text(
                "序号,文件名,课程ID,时长秒,大小MB,MD5\n001,a.mp4,cid,12.5,0.5,x\n",
                encoding="utf-8-sig",
            )
            jobs = load_jobs(index, Path(root))
        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0].course_id, "cid")
        self.assertEqual(jobs[0].audio_duration_ms, 12500)
