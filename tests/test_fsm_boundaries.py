from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from classroom_intent.fsm import EventStateMachine
from classroom_intent.models import (
    ACTION_CANDIDATE,
    INTENT_ANSWER_UNSPECIFIED,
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
    def test_name_only_after_large_gap_closes_previous_and_starts_new(self) -> None:
        with tempfile.TemporaryDirectory() as root:
            store = CourseStore(Path(root), "course")
            fsm = EventStateMachine(store=store, config=RunConfig())
            try:
                fsm.handle_segment(
                    TranscriptSegment(
                        "course", "v", 1, 0, 27500,
                        "蛋糕好，谁会读这个词？先来读一读。",
                    ),
                    AnalysisDecision(
                        action=ACTION_CANDIDATE,
                        intent_types=(INTENT_ANSWER_UNSPECIFIED,),
                        confidence=0.95,
                    ),
                )
                fsm.handle_segment(
                    TranscriptSegment("course", "v", 2, 33740, 34740, "来王迪"),
                    AnalysisDecision(),
                )
                fsm.handle_segment(
                    TranscriptSegment(
                        "course", "v", 3, 37020, 50100,
                        "为什么糕是用米字旁呢？你们知道吗？",
                    ),
                    AnalysisDecision(
                        action=ACTION_CANDIDATE,
                        intent_types=(INTENT_ANSWER_UNSPECIFIED,),
                        confidence=0.95,
                    ),
                )
                fsm.end_course(50100)
                events = store.list_events()
                self.assertEqual(len(events), 2)
                self.assertEqual(events[0].end_ms, 32500)
                self.assertEqual(events[1].start_ms, 33740)
                self.assertEqual(events[1].intent_types, [INTENT_STAND_ANSWER])
            finally:
                store.close()

    def test_name_only_within_merge_gap_still_merges(self) -> None:
        with tempfile.TemporaryDirectory() as root:
            store = CourseStore(Path(root), "course")
            fsm = EventStateMachine(store=store, config=RunConfig())
            try:
                fsm.handle_segment(
                    TranscriptSegment(
                        "course", "v", 1, 0, 27500,
                        "蛋糕好，谁会读这个词？先来读一读。",
                    ),
                    AnalysisDecision(
                        action=ACTION_CANDIDATE,
                        intent_types=(INTENT_ANSWER_UNSPECIFIED,),
                        confidence=0.95,
                    ),
                )
                fsm.handle_segment(
                    TranscriptSegment("course", "v", 2, 29700, 30700, "来王迪"),
                    AnalysisDecision(),
                )
                fsm.end_course(30700)
                events = store.list_events()
                self.assertEqual(len(events), 1)
                self.assertEqual(events[0].intent_types, [INTENT_STAND_ANSWER])
                self.assertEqual(
                    [item.segment_id for item in events[0].evidence],
                    ["course:v:1", "course:v:2"],
                )
            finally:
                store.close()

    def test_stable_revision_detaches_new_question_and_keeps_start(self) -> None:
        with tempfile.TemporaryDirectory() as root:
            store = CourseStore(Path(root), "course")
            fsm = EventStateMachine(store=store, config=RunConfig())
            try:
                fsm.handle_segment(
                    TranscriptSegment(
                        "course", "v", 1, 33740, 36280, "来，胡安迪，你来说。"
                    ),
                    AnalysisDecision(
                        action=ACTION_CANDIDATE,
                        intent_types=(INTENT_STAND_ANSWER,),
                        confidence=1.0,
                    ),
                )
                fsm.handle_segment(
                    TranscriptSegment(
                        "course",
                        "v",
                        2,
                        37020,
                        50100,
                        "一个一个米字旁加一个小鱼糕的糕啊，米字旁加个阳羔的羔，"
                        "它还是读作高为什么",
                    ),
                    AnalysisDecision(
                        action=ACTION_CANDIDATE,
                        intent_types=(INTENT_STAND_ANSWER,),
                        confidence=1.0,
                    ),
                )
                fsm.revise_segment(
                    TranscriptSegment(
                        "course",
                        "v",
                        2,
                        37020,
                        78780,
                        "一个一个米字旁加一个小鱼糕的糕啊，米字旁加个羊羔的羔，"
                        "它还是读作高。为什么糕是用米字旁呢？你们知道吗？来王宏瑞"
                        "高基本都是大米糖这些做的哦，所以它就跟大米有关系，所以他就"
                        "用了米字旁。那除了蛋糕，你们在生活当中还吃过或者是见过哪些"
                        "糕呢？谁来说说看来。",
                        stable=True,
                    ),
                    AnalysisDecision(
                        action=ACTION_CANDIDATE,
                        intent_types=(INTENT_ANSWER_UNSPECIFIED,),
                        confidence=0.98,
                    ),
                )
                fsm.handle_segment(
                    TranscriptSegment(
                        "course", "v", 3, 79460, 84180,
                        "以生年糕。是的，还有吗小乔",
                    ),
                    AnalysisDecision(
                        action=ACTION_CANDIDATE,
                        intent_types=(INTENT_ANSWER_UNSPECIFIED,),
                        confidence=0.95,
                    ),
                )
                fsm.revise_segment(
                    TranscriptSegment(
                        "course", "v", 3, 79460, 89200,
                        "以生年糕，是的，还有吗？小乔，高点，对，还有吗？来，许新元。",
                        stable=True,
                    ),
                    AnalysisDecision(
                        action=ACTION_CANDIDATE,
                        intent_types=(INTENT_ANSWER_UNSPECIFIED,),
                        confidence=0.95,
                    ),
                )
                fsm.end_course(89200)
                events = store.list_events()
                self.assertEqual(len(events), 2)
                self.assertEqual(events[0].intent_types, [INTENT_STAND_ANSWER])
                self.assertEqual(events[0].end_ms, 41280)
                self.assertEqual(events[1].start_ms, 67576)
                self.assertEqual(events[1].intent_types, [INTENT_ANSWER_UNSPECIFIED])
                self.assertEqual(
                    [item.segment_id for item in events[1].evidence],
                    ["course:v:2", "course:v:3"],
                )
            finally:
                store.close()

    def test_previous_event_keeps_response_tail_when_next_question_starts_late(self) -> None:
        with tempfile.TemporaryDirectory() as root:
            store = CourseStore(Path(root), "course")
            fsm = EventStateMachine(store=store, config=RunConfig())
            try:
                fsm.handle_segment(
                    TranscriptSegment(
                        "course", "v", 1, 0, 5000, "来，胡安迪，你来说。"
                    ),
                    AnalysisDecision(
                        action=ACTION_CANDIDATE,
                        intent_types=(INTENT_STAND_ANSWER,),
                        confidence=0.9,
                    ),
                )
                fsm.handle_segment(
                    TranscriptSegment(
                        "course",
                        "v",
                        2,
                        5000,
                        60000,
                        "一个一个米字旁加一个小鱼糕的糕啊，米字旁加个羊羔的羔，它还是读作高。"
                        "为什么糕是用米字旁呢？你们知道吗？",
                    ),
                    AnalysisDecision(
                        action=ACTION_CANDIDATE,
                        intent_types=(INTENT_ANSWER_UNSPECIFIED,),
                        confidence=0.9,
                    ),
                )
                first = store.list_events()[0]
                self.assertEqual(first.end_ms, 10000)
            finally:
                store.close()

    def test_named_response_merges_previous_question_and_promotes_to_stand(self) -> None:
        with tempfile.TemporaryDirectory() as root:
            store = CourseStore(Path(root), "course")
            fsm = EventStateMachine(store=store, config=RunConfig())
            try:
                fsm.handle_segment(
                    TranscriptSegment(
                        "course", "v", 1, 523380, 530200,
                        "什么是千人糕？爸爸怎么回答他的？",
                    ),
                    AnalysisDecision(
                        action=ACTION_CANDIDATE,
                        intent_types=(INTENT_ANSWER_UNSPECIFIED,),
                        confidence=0.9,
                    ),
                )
                event = fsm.handle_segment(
                    TranscriptSegment(
                        "course", "v", 2, 541300, 551100,
                        "好，我请天亮你来把你的答案读一次。",
                    ),
                    AnalysisDecision(
                        action=ACTION_CANDIDATE,
                        intent_types=(INTENT_STAND_ANSWER,),
                        confidence=0.9,
                    ),
                )
                fsm.end_course(551100)
                self.assertEqual(len(store.list_events()), 1)
                stored = store.list_events()[0]
                self.assertEqual(stored.start_ms, 523380)
                self.assertEqual(stored.intent_types, [INTENT_STAND_ANSWER])
                self.assertEqual(stored.end_ms, 551100)
            finally:
                store.close()

    def test_task_transition_closes_active_at_segment_start(self) -> None:
        with tempfile.TemporaryDirectory() as root:
            store = CourseStore(Path(root), "course")
            fsm = EventStateMachine(store=store, config=RunConfig())
            try:
                fsm.handle_segment(
                    TranscriptSegment(
                        "course", "v", 1, 0, 5000, "最后等于多少？"
                    ),
                    AnalysisDecision(
                        action=ACTION_CANDIDATE,
                        intent_types=(INTENT_ANSWER_UNSPECIFIED,),
                        confidence=0.9,
                    ),
                )
                fsm.handle_segment(
                    TranscriptSegment(
                        "course", "v", 2, 8000, 12000,
                        "好，接下来请你来继续啊第四题。",
                    ),
                    AnalysisDecision(),
                )
                fsm.end_course(60000)
                events = store.list_events()
                self.assertEqual(len(events), 1)
                self.assertEqual(events[0].end_ms, 8000)
            finally:
                store.close()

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


class SplitAndCloseBoundaryTests(unittest.TestCase):
    def _candidate(self, text: str, start: int, end: int):
        return AnalysisDecision(
            action=ACTION_CANDIDATE,
            intent_types=(INTENT_STAND_ANSWER,),
            confidence=0.9,
        )

    def test_new_content_question_at_next_segment_starts_new_event(self) -> None:
        with tempfile.TemporaryDirectory() as root:
            store = CourseStore(Path(root), "course")
            fsm = EventStateMachine(store=store, config=RunConfig())
            try:
                first = fsm.handle_segment(
                    TranscriptSegment(
                        "course",
                        "v",
                        1,
                        254840,
                        268140,
                        "25×2+25×4，好，朱雨辰，请问你25×2算的是什么？",
                    ),
                    self._candidate("", 254840, 268140),
                )
                second = fsm.handle_segment(
                    TranscriptSegment(
                        "course",
                        "v",
                        2,
                        271820,
                        284860,
                        "一共有多少个人去抬水浇树？25个组嘛。25×4算的是什么？",
                    ),
                    self._candidate("", 271820, 284860),
                )
                self.assertNotEqual(first.event_id, second.event_id)
                self.assertEqual(store.count_events(), 2)
                closed = store.get_event(first.event_id)
                self.assertEqual(closed.end_ms, 271820)
            finally:
                store.close()

    def test_feedback_lead_closes_active_event_at_segment_start(self) -> None:
        with tempfile.TemporaryDirectory() as root:
            store = CourseStore(Path(root), "course")
            fsm = EventStateMachine(store=store, config=RunConfig())
            try:
                event = fsm.handle_segment(
                    TranscriptSegment(
                        "course",
                        "v",
                        1,
                        271820,
                        284860,
                        "一共有多少个人去抬水浇树？25×4算的是什么？",
                    ),
                    self._candidate("", 271820, 284860),
                )
                closed = fsm.handle_segment(
                    TranscriptSegment(
                        "course", "v", 2, 287980, 292460, "对了，好，那我们把它算出来。"
                    ),
                    AnalysisDecision(),
                )
                self.assertEqual(closed.event_id, event.event_id)
                self.assertEqual(closed.end_ms, 287980)
                self.assertEqual(closed.status, "closed_completed")
            finally:
                store.close()


if __name__ == "__main__":
    unittest.main()
