from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from classroom_intent.closings import closing_cue_position, is_course_closing
from classroom_intent.fsm import EventStateMachine
from classroom_intent.models import (
    ACTION_CANDIDATE,
    ACTION_NONE,
    INTENT_ANSWER_UNSPECIFIED,
    INTENT_STAND_ANSWER,
    AnalysisDecision,
    RunConfig,
    TranscriptSegment,
)
from classroom_intent.rules import analyze_text
from classroom_intent.store import CourseStore


class ClosingCueTests(unittest.TestCase):
    def test_course_closing_is_not_confused_with_after_class(self) -> None:
        self.assertTrue(
            is_course_closing("好的，来下课起立，同学们再见，老师再见。")
        )
        self.assertFalse(is_course_closing("那没关系，下课再找好吧。"))
        self.assertFalse(is_course_closing("好，请坐。"))

    def test_explicit_sit_down_at_tail_is_closing(self) -> None:
        for text in (
            "50，25×4，100中间加起来等于150人。好，请坐。",
            "一个数乘另外两个数的和等于，这个数分别可以另外两个数再再相加。对了，乘法分配率是的，上课认真听就会了，坐下。",
            "C×A或者A×C好吧，然后呢……好，请坐，李子恒，你还有吗？",
        ):
            with self.subTest(text=text):
                self.assertIsNotNone(closing_cue_position(text))

    def test_closing_cue_followed_by_new_question_is_not_closing(self) -> None:
        for text in (
            "好请坐，那如果我现在是变成中间这里会是减号怎么办呢？比如说。",
            "好，请坐。这是乘法分贝率，把它反过来了是不是？好？再看下一个。",
        ):
            with self.subTest(text=text):
                self.assertIsNone(closing_cue_position(text))


class ClosingStateMachineTests(unittest.TestCase):
    def _fsm(self, root: str) -> tuple[CourseStore, EventStateMachine]:
        store = CourseStore(Path(root), "course_demo")
        fsm = EventStateMachine(store=store, config=RunConfig())
        return store, fsm

    def test_non_candidate_sit_down_closes_open_event(self) -> None:
        with tempfile.TemporaryDirectory() as root:
            store, fsm = self._fsm(root)
            try:
                fsm.handle_segment(
                    TranscriptSegment("course_demo", "v", 0, 0, 5000, "谁来说说？"),
                    AnalysisDecision(
                        action=ACTION_CANDIDATE,
                        intent_type=INTENT_ANSWER_UNSPECIFIED,
                        confidence=0.8,
                    ),
                )
                closed = fsm.handle_segment(
                    TranscriptSegment(
                        "course_demo", "v", 1, 10000, 12000, "好，请坐。"
                    ),
                    AnalysisDecision(action=ACTION_NONE),
                )
                self.assertIsNotNone(closed)
                self.assertEqual(closed.end_ms, 12000)
                self.assertEqual(closed.status, "closed_completed")
                self.assertIsNone(store.get_active_event())
            finally:
                store.close()

    def test_course_closing_closes_at_segment_start(self) -> None:
        with tempfile.TemporaryDirectory() as root:
            store, fsm = self._fsm(root)
            try:
                fsm.handle_segment(
                    TranscriptSegment("course_demo", "v", 0, 0, 5000, "谁来说说？"),
                    AnalysisDecision(
                        action=ACTION_CANDIDATE,
                        intent_type=INTENT_ANSWER_UNSPECIFIED,
                        confidence=0.8,
                    ),
                )
                closed = fsm.handle_segment(
                    TranscriptSegment(
                        "course_demo",
                        "v",
                        1,
                        35000,
                        36135,
                        "好的，来下课起立，同学们再见，老师再见。",
                    ),
                    AnalysisDecision(action=ACTION_NONE),
                )
                self.assertIsNotNone(closed)
                self.assertEqual(closed.end_ms, 35000)
                self.assertEqual(closed.status, "closed_completed")
                self.assertIsNone(store.get_active_event())
            finally:
                store.close()

    def test_relay_segment_merges_before_closing(self) -> None:
        with tempfile.TemporaryDirectory() as root:
            store, fsm = self._fsm(root)
            try:
                fsm.handle_segment(
                    TranscriptSegment("course_demo", "v", 0, 0, 5000, "交换位置可以吧，怎么说？"),
                    AnalysisDecision(
                        action=ACTION_CANDIDATE,
                        intent_type=INTENT_ANSWER_UNSPECIFIED,
                        confidence=0.8,
                    ),
                )
                closed = fsm.handle_segment(
                    TranscriptSegment(
                        "course_demo",
                        "v",
                        1,
                        21000,
                        23000,
                        "C×A或者A×C，然后呢，接下来轮到谁了？好，请坐。",
                    ),
                    AnalysisDecision(
                        action=ACTION_CANDIDATE,
                        intent_type=INTENT_STAND_ANSWER,
                        confidence=0.8,
                    ),
                )
                events = store.list_events()
                self.assertEqual(len(events), 1)
                self.assertEqual(events[0].start_ms, 0)
                self.assertEqual(events[0].end_ms, 23000)
                self.assertEqual(events[0].status, "closed_completed")
                self.assertEqual(
                    set(events[0].intent_types),
                    {INTENT_ANSWER_UNSPECIFIED, INTENT_STAND_ANSWER},
                )
                self.assertEqual(closed.event_id, events[0].event_id)
            finally:
                store.close()

    def test_name_before_question_becomes_event_start(self) -> None:
        with tempfile.TemporaryDirectory() as root:
            store, fsm = self._fsm(root)
            try:
                fsm.handle_segment(
                    TranscriptSegment("course_demo", "v", 0, 10000, 12000, "王子然。"),
                    AnalysisDecision(action=ACTION_NONE),
                )
                event = fsm.handle_segment(
                    TranscriptSegment("course_demo", "v", 1, 13000, 15000, "对不对？"),
                    AnalysisDecision(
                        action=ACTION_CANDIDATE,
                        intent_type=INTENT_ANSWER_UNSPECIFIED,
                        confidence=0.8,
                    ),
                )
                self.assertEqual(event.start_ms, 10000)
                self.assertEqual(event.intent_types, [INTENT_STAND_ANSWER])
                self.assertEqual(len(event.evidence), 2)
            finally:
                store.close()

    def test_name_too_far_before_question_is_not_prepended(self) -> None:
        with tempfile.TemporaryDirectory() as root:
            store, fsm = self._fsm(root)
            try:
                fsm.handle_segment(
                    TranscriptSegment("course_demo", "v", 0, 10000, 12000, "王子然。"),
                    AnalysisDecision(action=ACTION_NONE),
                )
                event = fsm.handle_segment(
                    TranscriptSegment("course_demo", "v", 1, 30000, 32000, "对不对？"),
                    AnalysisDecision(
                        action=ACTION_CANDIDATE,
                        intent_type=INTENT_ANSWER_UNSPECIFIED,
                        confidence=0.8,
                    ),
                )
                self.assertEqual(event.start_ms, 30000)
                self.assertEqual(len(event.evidence), 1)
            finally:
                store.close()

    def test_mid_text_sit_down_does_not_close(self) -> None:
        with tempfile.TemporaryDirectory() as root:
            store, fsm = self._fsm(root)
            try:
                fsm.handle_segment(
                    TranscriptSegment("course_demo", "v", 0, 0, 5000, "谁来说说？"),
                    AnalysisDecision(
                        action=ACTION_CANDIDATE,
                        intent_type=INTENT_ANSWER_UNSPECIFIED,
                        confidence=0.8,
                    ),
                )
                fsm.handle_segment(
                    TranscriptSegment(
                        "course_demo",
                        "v",
                        1,
                        10000,
                        20000,
                        "好请坐，那如果我现在是变成中间这里会是减号怎么办呢？比如说。",
                    ),
                    AnalysisDecision(action=ACTION_NONE),
                )
                self.assertIsNotNone(store.get_active_event())
                self.assertIsNone(store.list_events()[0].end_ms)
            finally:
                store.close()


class AnswerImperativeRuleTests(unittest.TestCase):
    def test_how_to_say_and_content_tell_request_are_candidates(self) -> None:
        for text in (
            "那这样的两句话你还可以怎么说呢？",
            "125×8+425×2+125×2好用，乘法分配率说一下。",
            "再说一遍，A×B减的。",
        ):
            with self.subTest(text=text):
                decision = analyze_text(text)
                self.assertEqual(decision.action, ACTION_CANDIDATE)
                self.assertEqual(
                    decision.intent_types, (INTENT_ANSWER_UNSPECIFIED,)
                )

    def test_teacher_led_tell_is_not_candidate(self) -> None:
        for text in (
            "好，那我们用文字来说一下，一个数乘两个数的差就等于这个数分别乘这两个数再相减。",
            "我们一起来把他的话说一下。一个数乘两个数的和等于这个数分别乘这两个数再相加。",
        ):
            with self.subTest(text=text):
                self.assertEqual(analyze_text(text).action, ACTION_NONE)


if __name__ == "__main__":
    unittest.main()
