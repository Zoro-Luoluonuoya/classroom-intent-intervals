from __future__ import annotations

import csv
import json
import tempfile
import unittest
from pathlib import Path

from scripts import build_event_label_draft as draft


def make_segment(
    segment_id: str,
    start_ms: int,
    end_ms: int,
    *,
    intent_types: str = "invite_answer_unspecified",
    text: str = "请回答",
    note: str = "",
    proposal_note: str = "",
    course_id: str = "c1",
) -> draft.PositiveSegment:
    return draft.PositiveSegment(
        segment_id=f"{course_id}:session:{segment_id}",
        course_id=course_id,
        start_ms=start_ms,
        end_ms=end_ms,
        text=text,
        intent_types=draft.parse_types(intent_types),
        note=note,
        proposal_note=proposal_note,
        source_file="synthetic.csv",
    )


class BuildEventLabelDraftTests(unittest.TestCase):
    def test_grouping_uses_inclusive_gap_boundary(self) -> None:
        segments = [
            make_segment("1", 0, 1000),
            make_segment("2", 2000, 3000),
            make_segment("3", 4001, 5000),
        ]

        at_boundary = draft.build_candidates(segments, 1000)
        above_boundary = draft.build_candidates(segments, 1001)

        self.assertEqual([(g.start_ms, g.end_ms) for g in at_boundary], [(0, 3000), (4001, 5000)])
        self.assertEqual([(g.start_ms, g.end_ms) for g in above_boundary], [(0, 5000)])

    def test_zero_threshold_merges_touching_but_not_one_ms_gap(self) -> None:
        segments = [
            make_segment("1", 0, 1000),
            make_segment("2", 1000, 2000),
            make_segment("3", 2001, 3000),
        ]
        groups = draft.build_candidates(segments, 0)
        self.assertEqual([(g.start_ms, g.end_ms) for g in groups], [(0, 2000), (2001, 3000)])

    def test_courses_are_never_merged_and_adjacent_gaps_are_recorded(self) -> None:
        segments = [
            make_segment("1", 0, 1000, course_id="c1"),
            make_segment("2", 1500, 2000, course_id="c1"),
            make_segment("1", 1200, 1800, course_id="c2"),
        ]
        groups = draft.build_candidates(segments, 1000)
        self.assertEqual([g.course_id for g in groups], ["c1", "c2"])
        self.assertEqual(len(groups[0].segments), 2)
        self.assertTrue(any(reason.startswith("merged_across_gap:") for reason in groups[0].review_reasons))
        self.assertEqual(len(groups[1].segments), 1)

    def test_multilabel_is_union_and_evidence_preserves_segments(self) -> None:
        segments = [
            make_segment(
                "1",
                0,
                1000,
                intent_types="invite_hand_raise",
                text="会的同学请举手回答",
            ),
            make_segment(
                "2",
                1200,
                2000,
                intent_types="invite_stand_answer;invite_answer_unspecified",
                text="请起立说明理由",
            ),
        ]
        groups = draft.build_candidates(segments, 1000)
        self.assertEqual(len(groups), 1)
        group = groups[0]
        self.assertEqual(
            group.intent_types,
            (
                "invite_answer_unspecified",
                "invite_hand_raise",
                "invite_stand_answer",
            ),
        )
        self.assertEqual([item.segment_id for item in group.segments], [
            "c1:session:1",
            "c1:session:2",
        ])
        row = draft.candidate_row(group)
        self.assertEqual(row["needs_review"], 1)
        self.assertEqual(row["label_status"], draft.LABEL_STATUS)
        self.assertIn("会的同学请举手回答 || 请起立说明理由", row["evidence_text"])

    def test_long_and_mixed_segments_are_explicitly_flagged(self) -> None:
        segments = [
            make_segment(
                "1",
                0,
                25_000,
                text="对不对？不对不对，我们继续。",
                note="ASR 片段混入学生回答",
                proposal_note="暂记 1，需复核",
            )
        ]
        group = draft.build_candidates(segments, 0)[0]
        reasons = ";".join(group.review_reasons)
        self.assertIn("candidate_boundary_unconfirmed", reasons)
        self.assertIn("long_segment:1=25000ms", reasons)
        self.assertIn("mixed_student_response_from_note:1", reasons)
        self.assertIn("mixed_student_response_suspected:1=不对不对", reasons)
        self.assertIn("source_note_requires_review:1", reasons)

    def test_empty_positive_input_produces_no_candidates(self) -> None:
        self.assertEqual(draft.build_candidates([], 1000), [])
        summary = draft.build_summary([], {1000: []}, [Path("empty.csv")], 0, [])
        self.assertEqual(summary["positive_segments"], 0)
        self.assertEqual(summary["thresholds"]["1000"]["candidate_count"], 0)

    def test_load_filters_non_events_and_strips_bom(self) -> None:
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "labels.csv"
            path.write_text(
                "\ufeffsegment_id,start_ms,end_ms,text,human_is_event,human_intent_types,note,proposal_note\n"
                "c1:session:1,0,1000,不是事件,0,,\n"
                "c1:session:2,1000,2000,请回答,1,invite_answer_unspecified,,\n",
                encoding="utf-8",
            )
            segments, warnings, source_rows = draft.load_positive_segments([path])
        self.assertEqual(source_rows, 2)
        self.assertEqual(len(segments), 1)
        self.assertEqual(segments[0].segment_id, "c1:session:2")
        self.assertEqual(warnings, [])

    def test_existing_output_directory_is_never_overwritten(self) -> None:
        with tempfile.TemporaryDirectory() as root:
            out_dir = Path(root) / "existing"
            out_dir.mkdir()
            sentinel = out_dir / "keep.txt"
            sentinel.write_text("must survive", encoding="utf-8")
            with self.assertRaisesRegex(FileExistsError, "拒绝覆盖"):
                draft.write_draft_outputs(out_dir, {0: []}, {"schema": draft.SCHEMA})
            self.assertEqual(sentinel.read_text(encoding="utf-8"), "must survive")
            self.assertEqual(sorted(path.name for path in out_dir.iterdir()), ["keep.txt"])

    def test_new_output_directory_writes_threshold_files_and_summary(self) -> None:
        groups = {0: draft.build_candidates([make_segment("1", 0, 1000)], 0)}
        summary = draft.build_summary([], groups, [Path("synthetic.csv")], 1, [])
        with tempfile.TemporaryDirectory() as root:
            out_dir = Path(root) / "new"
            written = draft.write_draft_outputs(out_dir, groups, summary)
            self.assertEqual(
                [path.name for path in written],
                ["threshold_0ms.csv", "summary.json"],
            )
            with (out_dir / "threshold_0ms.csv").open(encoding="utf-8", newline="") as handle:
                rows = list(csv.DictReader(handle))
            self.assertEqual(rows[0]["label_status"], draft.LABEL_STATUS)
            payload = json.loads((out_dir / "summary.json").read_text(encoding="utf-8"))
            self.assertTrue(payload["draft_only"])


if __name__ == "__main__":
    unittest.main()
