from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from scripts import latency_summary as ls


def write_manifest(root: Path, name: str, status: str, latencies, tail: int = 0) -> None:
    course = root / name
    course.mkdir()
    payload = {
        "course_id": name,
        "seq": name,
        "status": status,
        "tail_unprocessed_ms": tail,
        "event_timings": [
            {"event_id": f"e{i}", "evidence_end_ms": 0, "output_wall_ms": value, "latency_ms": value}
            for i, value in enumerate(latencies)
        ],
    }
    (course / "manifest.json").write_text(
        json.dumps(payload, ensure_ascii=False), encoding="utf-8"
    )


def write_events(root: Path, name: str, event_ids) -> None:
    path = root / name / "events.jsonl"
    with path.open("w", encoding="utf-8") as handle:
        for event_id in event_ids:
            handle.write(json.dumps({"event_id": event_id}) + "\n")


class LatencySummaryTests(unittest.TestCase):
    def test_collects_completed_courses_and_computes_p95(self) -> None:
        with tempfile.TemporaryDirectory() as root:
            run_root = Path(root)
            write_manifest(run_root, "c1", "completed", [1000, 2000, 3000, 4000, 50000])
            result = ls.collect(run_root)
        self.assertEqual(result["event_count"], 5)
        self.assertEqual(result["p50_ms"], 3000)
        self.assertEqual(result["p95_ms"], 50000)
        self.assertTrue(result["meets_p95"] is False)

    def test_partial_is_excluded_by_default(self) -> None:
        with tempfile.TemporaryDirectory() as root:
            run_root = Path(root)
            write_manifest(run_root, "done", "completed", [1000])
            write_manifest(run_root, "partial", "partial", [90000], tail=5000)
            default = ls.collect(run_root)
            included = ls.collect(run_root, include_partial=True)
        self.assertEqual(default["course_count"], 1)
        self.assertEqual(default["event_count"], 1)
        self.assertEqual(included["course_count"], 2)
        self.assertEqual(included["event_count"], 2)
        self.assertTrue(any("tail_unprocessed_ms=5000" in item for item in included["warnings"]))

    def test_empty_events_are_reported_not_treated_as_zero_latency(self) -> None:
        with tempfile.TemporaryDirectory() as root:
            run_root = Path(root)
            write_manifest(run_root, "empty", "completed", [])
            result = ls.collect(run_root)
        self.assertEqual(result["event_count"], 0)
        self.assertIsNone(result["p95_ms"])
        self.assertFalse(result["meets_p95"])
        self.assertTrue(any("没有可用" in item for item in result["warnings"]))

    def test_legacy_timing_without_latency_ms_is_derived(self) -> None:
        with tempfile.TemporaryDirectory() as root:
            course = Path(root) / "legacy"
            course.mkdir()
            manifest = {
                "course_id": "legacy",
                "status": "completed",
                "tail_unprocessed_ms": 0,
                "event_timings": [
                    {"event_id": "e1", "evidence_end_ms": 5000, "output_wall_ms": 8000}
                ],
            }
            (course / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
            result = ls.collect(Path(root))
        self.assertEqual(result["event_latencies_ms"], [3000])

    def test_final_event_p95_excludes_retracted_timings(self) -> None:
        with tempfile.TemporaryDirectory() as root:
            run_root = Path(root)
            write_manifest(run_root, "mixed", "completed", [1000, 50000])
            write_events(run_root, "mixed", ["e0"])
            result = ls.collect(run_root)
        self.assertEqual(result["event_count"], 2)
        self.assertEqual(result["final_event_count"], 1)
        self.assertEqual(result["final_p95_ms"], 1000)
        self.assertEqual(result["p95_ms"], 50000)
        self.assertEqual(result["acceptance_p95_ms"], 1000)
        self.assertTrue(any("不对应最终事件" in item for item in result["warnings"]))


if __name__ == "__main__":
    unittest.main()
