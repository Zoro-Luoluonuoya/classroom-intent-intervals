from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from classroom_intent.fsm import EventStateMachine
from classroom_intent.models import (
    ACTION_CANDIDATE,
    INTENT_STAND_ANSWER,
    AnalysisDecision,
    RunConfig,
    TranscriptSegment,
)
from classroom_intent.store import CourseStore


def _decision() -> AnalysisDecision:
    return AnalysisDecision(
        action=ACTION_CANDIDATE,
        intent_types=(INTENT_STAND_ANSWER,),
        confidence=0.9,
    )


class BoundaryStateMachineTests(unittest.TestCase):
    def test_event_start_moves_to_question_inside_explanation(self) -> None:
        with tempfile.TemporaryDirectory() as root:
            store = CourseStore(Path(root), "course")
            fsm = EventStateMachine(store=store, config=RunConfig())
            try:
                event = fsm.handle_segment(
                    TranscriptSegment(
                        "course",
                        "v",
                        1,
                        432680,
                        459000,
                        "一个是不能乘两个数的，和等于这个数分别乘这两个数再相加，"
                        "这叫做乘法分配率。好，那可以用字母表示吗？用字母表示啊，孙梦洁。",
                    ),
                    _decision(),
                )
                self.assertIsNotNone(event)
                self.assertGreater(event.start_ms, 432680)
                self.assertLess(event.start_ms, 459000)
            finally:
                store.close()

    def test_restatement_merges_across_longer_student_answer_gap(self) -> None:
        with tempfile.TemporaryDirectory() as root:
            store = CourseStore(Path(root), "course")
            fsm = EventStateMachine(store=store, config=RunConfig())
            try:
                first = fsm.handle_segment(
                    TranscriptSegment(
                        "course",
                        "v",
                        1,
                        432680,
                        459000,
                        "一个是不能乘两个数的，和等于这个数分别乘这两个数再相加，"
                        "这叫做乘法分配率。好，那可以用字母表示吗？用字母表示啊，孙梦洁。",
                    ),
                    _decision(),
                )
                second = fsm.handle_segment(
                    TranscriptSegment(
                        "course", "v", 2, 470300, 475800, "再说一遍，A×B减的。"
                    ),
                    _decision(),
                )
                self.assertEqual(first.event_id, second.event_id)
                self.assertEqual(store.count_events(), 1)
                self.assertEqual(len(second.evidence), 2)
            finally:
                store.close()


if __name__ == "__main__":
    unittest.main()
