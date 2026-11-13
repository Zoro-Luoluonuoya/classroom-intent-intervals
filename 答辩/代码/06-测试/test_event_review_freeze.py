from __future__ import annotations

import csv
import json
import tempfile
import unittest
from pathlib import Path

from scripts import evaluate_events
from scripts import freeze_event_labels as freeze
from scripts import prepare_event_review_sheet as review


CANDIDATE_FIELDS = [
    "course_id",
    "intent_types",
    "start_ms",
    "end_ms",
    "segment_ids",
    "evidence_text",
    "needs_review",
    "review_reasons",
    "candidate_id",
    "label_status",
    "segment_count",
    "duration_ms",
    "source_files",
]


def write_candidates(path: Path) -> None:
    rows = [
        {
            "course_id": "c1",
            "intent_types": "invite_answer_unspecified",
            "start_ms": 1000,
            "end_ms": 2000,
            "segment_ids": "c1:s:4",
            "evidence_text": "请回答",
            "needs_review": 1,
            "review_reasons": "candidate_boundary_unconfirmed",
            "candidate_id": "draft:c1:t0:4-4",
            "label_status": review.DRAFT_STATUS,
            "segment_count": 1,
            "duration_ms": 1000,
            "source_files": "labels.csv",
        },
        {
            "course_id": "c1",
            "intent_types": "invite_answer_unspecified",
            "start_ms": 3000,
            "end_ms": 5000,
            "segment_ids": "c1:s:5;c1:s:6",
            "evidence_text": "第一问 || 第二问",
            "needs_review": 1,
            "review_reasons": "candidate_boundary_unconfirmed;long_candidate=2000ms",
            "candidate_id": "draft:c1:t0:5-6",
            "label_status": review.DRAFT_STATUS,
            "segment_count": 2,
            "duration_ms": 2000,
            "source_files": "labels.csv",
        },
        {
            "course_id": "c1",
            "intent_types": "invite_answer_unspecified",
            "start_ms": 6000,
            "end_ms": 7000,
            "segment_ids": "c1:s:7",
            "evidence_text": "大家安静",
            "needs_review": 1,
            "review_reasons": "mixed_student_response_suspected:7",
            "candidate_id": "draft:c1:t0:7-7",
            "label_status": review.DRAFT_STATUS,
            "segment_count": 1,
            "duration_ms": 1000,
            "source_files": "labels.csv",
        },
    ]
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=CANDIDATE_FIELDS)
        writer.writeheader()
        writer.writerows(rows)


class PrepareReviewSheetTests(unittest.TestCase):
    def test_prepares_blank_review_rows_and_batches(self) -> None:
        with tempfile.TemporaryDirectory() as root:
            root_path = Path(root)
            source = root_path / "candidates.csv"
            out = root_path / "review"
            write_candidates(source)
            review.write_outputs(review.load_candidates(source), source, out, force=False)

            with (out / "review.csv").open("r", encoding="utf-8-sig", newline="") as handle:
                rows = list(csv.DictReader(handle))
            self.assertEqual(len(rows), 3)
            self.assertEqual([row["review_batch"] for row in rows], ["1", "2", "3"])
            self.assertTrue(all(row["human_is_event"] == "" for row in rows))
            self.assertIn("human_start_ms", rows[0])
            self.assertIn("human_split_points_ms", rows[0])
            self.assertIn("human_split_types", rows[0])
            self.assertEqual(rows[0]["human_start_ms"], "")
            self.assertEqual(rows[0]["human_split_points_ms"], "")
            self.assertEqual(rows[0]["human_split_types"], "")
            self.assertEqual([row["review_priority"] for row in rows], ["normal", "high", "high"])
            self.assertEqual(rows[1]["listen_start_s"], "1.0")
            self.assertEqual(rows[1]["listen_end_s"], "10.0")

            summary = json.loads((out / "summary.json").read_text(encoding="utf-8"))
            self.assertEqual(summary["candidate_count"], 3)
            self.assertEqual(summary["high_priority_count"], 2)
            markdown = (out / "review.md").read_text(encoding="utf-8")
            self.assertIn("候选事件：3", markdown)
            self.assertIn(r"第一问 \|\| 第二问", markdown)

    def test_refuses_to_overwrite_without_force(self) -> None:
        with tempfile.TemporaryDirectory() as root:
            root_path = Path(root)
            source = root_path / "candidates.csv"
            out = root_path / "review"
            write_candidates(source)
            candidates = review.load_candidates(source)
            review.write_outputs(candidates, source, out, force=False)
            with self.assertRaises(FileExistsError):
                review.write_outputs(candidates, source, out, force=False)
            review.write_outputs(candidates, source, out, force=True)


class FreezeEventLabelsTests(unittest.TestCase):
    def _filled_review(self, root: Path) -> Path:
        source = root / "candidates.csv"
        out_dir = root / "review"
        write_candidates(source)
        review.write_outputs(review.load_candidates(source), source, out_dir, force=False)
        path = out_dir / "review.csv"
        with path.open("r", encoding="utf-8-sig", newline="") as handle:
            fieldnames = next(csv.reader(handle))
            handle.seek(0)
            rows = list(csv.DictReader(handle))
        rows[0].update(
            {
                "human_is_event": "1",
                "human_intent_types": "invite_hand_raise",
                "true_end_ms": "2600",
                "human_end_status": "closed_completed",
                "reviewed_by": "tester",
            }
        )
        rows[1].update(
            {
                "human_is_event": "0",
                "human_note": "学生回答混入，不计入",
                "reviewed_by": "tester",
            }
        )
        rows[2].update(
            {
                "human_is_event": "1",
                "human_intent_types": "invite_answer_unspecified",
                "true_end_ms": "7400",
                "reviewed_by": "tester",
            }
        )
        with path.open("w", encoding="utf-8-sig", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=fieldnames)
            writer.writeheader()
            writer.writerows(rows)
        return path

    def test_freezes_only_reviewed_positives_and_evaluate_events_accepts_output(self) -> None:
        with tempfile.TemporaryDirectory() as root:
            root_path = Path(root)
            review_path = self._filled_review(root_path)
            out = root_path / "017_events_frozen.csv"
            events, summary = freeze.load_frozen_events(review_path)
            freeze.write_outputs(events, summary, out, force=False)

            with out.open("r", encoding="utf-8-sig", newline="") as handle:
                rows = list(csv.DictReader(handle))
            self.assertEqual(len(rows), 2)
            self.assertEqual(rows[0]["event_id"], "label:c1:0001")
            self.assertEqual(rows[0]["intent_types"], "invite_hand_raise")
            self.assertEqual(rows[0]["end_ms"], "2600")
            self.assertEqual(rows[1]["end_status"], "unknown")
            self.assertNotIn("human_is_event", rows[0])
            self.assertNotIn("segment_id", rows[0])

            labels, warnings = evaluate_events.load_labels(out)
            self.assertEqual(len(labels), 2)
            self.assertEqual(warnings, [])
            self.assertEqual(summary["positive_events"], 2)
            self.assertEqual(summary["negative_candidates"], 1)
            self.assertEqual(summary["by_intent_type"], {"invite_hand_raise": 1, "invite_answer_unspecified": 1})

    def test_blank_decision_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as root:
            root_path = Path(root)
            review_path = self._filled_review(root_path)
            with review_path.open("r", encoding="utf-8-sig", newline="") as handle:
                fieldnames = next(csv.reader(handle))
                handle.seek(0)
                rows = list(csv.DictReader(handle))
            rows[0]["human_is_event"] = ""
            with review_path.open("w", encoding="utf-8-sig", newline="") as handle:
                writer = csv.DictWriter(handle, fieldnames=fieldnames)
                writer.writeheader()
                writer.writerows(rows)
            with self.assertRaisesRegex(ValueError, "未填写 human_is_event"):
                freeze.load_frozen_events(review_path)

    def test_positive_requires_true_end_and_reviewer(self) -> None:
        with tempfile.TemporaryDirectory() as root:
            root_path = Path(root)
            review_path = self._filled_review(root_path)
            with review_path.open("r", encoding="utf-8-sig", newline="") as handle:
                fieldnames = next(csv.reader(handle))
                handle.seek(0)
                rows = list(csv.DictReader(handle))
            rows[0]["true_end_ms"] = ""
            with review_path.open("w", encoding="utf-8-sig", newline="") as handle:
                writer = csv.DictWriter(handle, fieldnames=fieldnames)
                writer.writeheader()
                writer.writerows(rows)
            with self.assertRaisesRegex(ValueError, "true_end_ms"):
                freeze.load_frozen_events(review_path)

    def _rewrite_first_row(self, review_path: Path, **updates: str) -> None:
        with review_path.open("r", encoding="utf-8-sig", newline="") as handle:
            fieldnames = next(csv.reader(handle))
            handle.seek(0)
            rows = list(csv.DictReader(handle))
        rows[0].update(updates)
        with review_path.open("w", encoding="utf-8-sig", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=fieldnames)
            writer.writeheader()
            writer.writerows(rows)

    def test_human_start_can_move_earlier_or_later(self) -> None:
        with tempfile.TemporaryDirectory() as root:
            root_path = Path(root)
            review_path = self._filled_review(root_path)
            with review_path.open("r", encoding="utf-8-sig", newline="") as handle:
                fieldnames = next(csv.reader(handle))
                handle.seek(0)
                rows = list(csv.DictReader(handle))
            rows[0]["human_start_ms"] = "500"
            rows[2]["human_start_ms"] = "6500"
            with review_path.open("w", encoding="utf-8-sig", newline="") as handle:
                writer = csv.DictWriter(handle, fieldnames=fieldnames)
                writer.writeheader()
                writer.writerows(rows)

            events, _ = freeze.load_frozen_events(review_path)
            self.assertEqual([event.start_ms for event in events], [500, 6500])

    def test_split_points_create_multiple_events(self) -> None:
        with tempfile.TemporaryDirectory() as root:
            root_path = Path(root)
            review_path = self._filled_review(root_path)
            self._rewrite_first_row(review_path, human_split_points_ms="1800")

            events, summary = freeze.load_frozen_events(review_path)
            self.assertEqual(len(events), 3)
            self.assertEqual([(event.start_ms, event.end_ms) for event in events[:2]], [(1000, 1800), (1800, 2600)])
            self.assertIn("split=1/2", events[0].review_note)
            self.assertIn("split=2/2", events[1].review_note)
            self.assertEqual(summary["positive_events"], 3)
            self.assertEqual(summary["split_candidates"], 1)
            self.assertEqual(summary["events_from_split_candidates"], 2)

    def test_split_point_outside_event_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as root:
            root_path = Path(root)
            review_path = self._filled_review(root_path)
            self._rewrite_first_row(review_path, human_split_points_ms="900")
            with self.assertRaisesRegex(ValueError, "human_split_points_ms"):
                freeze.load_frozen_events(review_path)

    def test_split_types_allow_different_types_per_part(self) -> None:
        with tempfile.TemporaryDirectory() as root:
            root_path = Path(root)
            review_path = self._filled_review(root_path)
            self._rewrite_first_row(
                review_path,
                human_split_points_ms="1800",
                human_split_types="invite_hand_raise||invite_answer_unspecified",
            )
            events, _ = freeze.load_frozen_events(review_path)
            self.assertEqual(events[0].intent_types, ("invite_hand_raise",))
            self.assertEqual(events[1].intent_types, ("invite_answer_unspecified",))

    def test_split_types_count_mismatch_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as root:
            root_path = Path(root)
            review_path = self._filled_review(root_path)
            self._rewrite_first_row(
                review_path,
                human_split_points_ms="1800",
                human_split_types="invite_hand_raise",
            )
            with self.assertRaisesRegex(ValueError, "human_split_types"):
                freeze.load_frozen_events(review_path)


if __name__ == "__main__":
    unittest.main()
