from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from scripts import evaluate_events as ev


EVENT_KEYS = {
    "event_id": "p1",
    "course_id": "c1",
    "intent_types": ["invite_answer_unspecified"],
    "start_ms": 1000,
    "end_ms": 3000,
    "status": "closed_completed",
    "evidence": [],
}


class EventEvaluationTests(unittest.TestCase):
    def test_multilabel_is_counted_once_per_intent_type(self) -> None:
        labels = [
            ev.Window("l1", "c1", "invite_answer_unspecified", 1000, 3000),
            ev.Window("l1", "c1", "invite_hand_raise", 1000, 3000),
        ]
        predictions = [
            ev.Window("p1", "c1", "invite_answer_unspecified", 1000, 3000),
            ev.Window("p1", "c1", "invite_hand_raise", 1000, 3000),
        ]
        result = ev.evaluate(labels, predictions, 0.5)
        self.assertEqual(result["overall"]["tp"], 2)
        self.assertEqual(result["overall"]["precision"], 1.0)
        self.assertEqual(result["overall"]["recall"], 1.0)
        self.assertEqual(
            result["by_intent_type"]["invite_hand_raise"]["tp"], 1
        )

    def test_iou_threshold_is_inclusive(self) -> None:
        label = [ev.Window("l1", "c1", "invite_answer_unspecified", 0, 100)]
        exact = [ev.Window("p1", "c1", "invite_answer_unspecified", 50, 100)]
        below = [ev.Window("p1", "c1", "invite_answer_unspecified", 51, 100)]
        self.assertEqual(ev.evaluate(label, exact, 0.5)["overall"]["tp"], 1)
        self.assertEqual(ev.evaluate(label, below, 0.5)["overall"]["fn"], 1)
        self.assertEqual(ev.evaluate(label, below, 0.5)["overall"]["fp"], 1)

    def test_one_to_one_matching_leaves_duplicate_as_fp(self) -> None:
        labels = [
            ev.Window("l1", "c1", "invite_answer_unspecified", 0, 1000),
            ev.Window("l2", "c1", "invite_answer_unspecified", 2000, 3000),
        ]
        predictions = [
            ev.Window("p1", "c1", "invite_answer_unspecified", 0, 1000),
            ev.Window("p2", "c1", "invite_answer_unspecified", 0, 1000),
        ]
        result = ev.evaluate(labels, predictions, 0.5)
        self.assertEqual(result["overall"], {
            "tp": 1, "fp": 1, "fn": 1, "precision": 0.5, "recall": 0.5
        })

    def test_boundary_error_is_reported_separately(self) -> None:
        labels = [ev.Window("l1", "c1", "invite_answer_unspecified", 0, 1000)]
        predictions = [ev.Window("p1", "c1", "invite_answer_unspecified", 100, 900)]
        result = ev.evaluate(labels, predictions, 0.5)
        self.assertEqual(result["overall"]["tp"], 1)
        self.assertEqual(result["boundary_error_ms"]["start_error_ms"]["median"], 100)
        self.assertEqual(result["boundary_error_ms"]["end_error_ms"]["p95"], 100.0)

    def test_csv_loader_accepts_event_level_human_types(self) -> None:
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "labels.csv"
            path.write_text(
                "event_id,course_id,human_intent_types,start_ms,end_ms\n"
                "l1,c1,invite_answer_unspecified,0,1000\n",
                encoding="utf-8",
            )
            labels, warnings = ev.load_labels(path)
        self.assertEqual(len(labels), 1)
        self.assertEqual(labels[0].event_id, "l1")
        self.assertEqual(warnings, [])

    def test_segment_level_labels_are_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "segments.csv"
            path.write_text(
                "segment_id,course_id,human_intent_types,start_ms,end_ms,human_is_event\n"
                "s1,c1,invite_answer_unspecified,0,1000,1\n",
                encoding="utf-8",
            )
            with self.assertRaisesRegex(ValueError, "片段级标注"):
                ev.load_labels(path)

    def test_retracted_events_are_ignored_and_missing_end_uses_evidence(self) -> None:
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "events.jsonl"
            retracted = dict(EVENT_KEYS, event_id="old", status="retracted")
            open_event = dict(EVENT_KEYS, event_id="new", end_ms=None)
            open_event["evidence"] = [{"start_ms": 1000, "end_ms": 2500}]
            path.write_text(
                json.dumps(retracted, ensure_ascii=False) + "\n" +
                json.dumps(open_event, ensure_ascii=False) + "\n",
                encoding="utf-8",
            )
            windows, warnings = ev.load_events(path)
        self.assertEqual([item.event_id for item in windows], ["new"])
        self.assertEqual(windows[0].end_ms, 2500)
        self.assertTrue(any("没有 end_ms" in item for item in warnings))

    def test_labels_are_grouped_by_course(self) -> None:
        labels = [
            ev.Window("l1", "c1", "invite_answer_unspecified", 0, 1000),
            ev.Window("l2", "c2", "invite_answer_unspecified", 0, 1000),
        ]
        predictions = [
            ev.Window("p1", "c1", "invite_answer_unspecified", 0, 1000),
        ]
        result = ev.evaluate(labels, predictions, 0.5)
        self.assertEqual(result["overall"]["tp"], 1)
        self.assertEqual(result["overall"]["fn"], 1)


if __name__ == "__main__":
    unittest.main()
