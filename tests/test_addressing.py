from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from classroom_intent.addressing import (
    apply_individual_address_policy,
    is_individual_name_only,
    mentions_individual_address,
    mentions_named_response,
    mentions_trailing_individual,
    trim_history_at_group,
)
from classroom_intent.fsm import EventStateMachine
from classroom_intent.models import (
    ACTION_CANDIDATE,
    ACTION_NONE,
    INTENT_ANSWER_UNSPECIFIED,
    INTENT_HAND_RAISE,
    INTENT_STAND_ANSWER,
    AnalysisDecision,
    RunConfig,
    TranscriptSegment,
)
from classroom_intent.nlp import NlpCache, NlpUsage, PlatformNlpAnalyzer
from classroom_intent.rules import RuleIntentAnalyzer, analyze_text
from classroom_intent.store import CourseStore


class AddressDetectionTests(unittest.TestCase):
    def test_named_response_pattern(self) -> None:
        self.assertTrue(
            mentions_named_response("好，我请天亮你来把你的答案读一次。")
        )
        self.assertFalse(mentions_named_response("我请个人再来读一次。"))

    def test_multiple_individual_cues_do_not_inherit_previous_name(self) -> None:
        self.assertEqual(
            apply_individual_address_policy(
                (INTENT_ANSWER_UNSPECIFIED,),
                "你来说，我喜欢吃牛瓜。嗯，你来说，我最喜欢吃的是那个草莓味的软糖。",
                history_texts=("来乐怡，我喜欢吃棉花糖。",),
            ),
            (INTENT_ANSWER_UNSPECIFIED,),
        )

    def test_individual_names_are_detected(self) -> None:
        for text in (
            "好，朱雨辰，请问你25×2算的是什么？",
            "在哪里存在的分配率？黄一中。",
        ):
            with self.subTest(text=text):
                self.assertTrue(mentions_individual_address(text))
        for text in ("嗯，魏云清。", "好最后一个李先生。", "王子然"):
            with self.subTest(text=text):
                self.assertTrue(is_individual_name_only(text))

    def test_non_name_phrases_do_not_trigger(self) -> None:
        for text in (
            "高一点，再说一遍",
            "王老师，你来说说",
            "同学们，请回答",
            "周围有什么",
        ):
            with self.subTest(text=text):
                self.assertFalse(mentions_individual_address(text))

    def test_name_only_requires_whole_segment_to_be_a_name(self) -> None:
        self.assertTrue(is_individual_name_only("嗯，魏云清。"))
        self.assertFalse(is_individual_name_only("夏天，快回来"))
        self.assertFalse(is_individual_name_only("李子恒，你还有吗"))

    def test_policy_only_replaces_unspecified(self) -> None:
        self.assertEqual(
            apply_individual_address_policy(
                (INTENT_ANSWER_UNSPECIFIED,), "朱雨辰，你来说说"
            ),
            (INTENT_STAND_ANSWER,),
        )
        self.assertEqual(
            apply_individual_address_policy(
                (INTENT_HAND_RAISE,), "朱雨辰，请举手回答"
            ),
            (INTENT_HAND_RAISE,),
        )
        self.assertEqual(
            apply_individual_address_policy(
                (INTENT_ANSWER_UNSPECIFIED,), "那你再来说说"
            ),
            (INTENT_ANSWER_UNSPECIFIED,),
        )

    def test_trailing_name_glued_after_filler_is_detected(self) -> None:
        self.assertTrue(
            mentions_trailing_individual("再相加好第二个夏天。")
        )
        for text in ("这个时候应该怎么写", "这个方法很好", "第二个问题"):
            with self.subTest(text=text):
                self.assertFalse(mentions_trailing_individual(text))

    def test_group_instruction_resets_name_inheritance(self) -> None:
        self.assertEqual(
            trim_history_at_group(["嗯，魏云清。", "我们一起来说一下。"]),
            ["我们一起来说一下。"],
        )
        self.assertEqual(
            apply_individual_address_policy(
                (INTENT_ANSWER_UNSPECIFIED,),
                "这一题对不对？",
                ("我们一起来说一下。",),
            ),
            (INTENT_ANSWER_UNSPECIFIED,),
        )

    def test_history_can_carry_same_student_to_follow_up(self) -> None:
        self.assertEqual(
            apply_individual_address_policy(
                (INTENT_ANSWER_UNSPECIFIED,),
                "那你再来说说",
                ("嗯，魏云清。",),
            ),
            (INTENT_STAND_ANSWER,),
        )

    def test_group_question_does_not_inherit_previous_student(self) -> None:
        self.assertEqual(
            apply_individual_address_policy(
                (INTENT_ANSWER_UNSPECIFIED,),
                "同学们，这一题对不对？",
                ("嗯，魏云清。",),
            ),
            (INTENT_ANSWER_UNSPECIFIED,),
        )


class RulePolicyTests(unittest.TestCase):
    def test_rule_marks_named_student_as_stand(self) -> None:
        decision = analyze_text("朱雨辰，你来说说")
        self.assertEqual(decision.action, ACTION_CANDIDATE)
        self.assertEqual(decision.intent_types, (INTENT_STAND_ANSWER,))

    def test_rule_keeps_explicit_hand_raise(self) -> None:
        decision = analyze_text("同学们，请举手回答")
        self.assertEqual(decision.action, ACTION_CANDIDATE)
        self.assertEqual(decision.intent_types, (INTENT_HAND_RAISE,))

    def test_rule_analyzer_uses_recent_name_context(self) -> None:
        current = TranscriptSegment(
            course_id="c",
            voice_id="v",
            index=1,
            start_ms=220900,
            end_ms=224400,
            text="那你再来说说",
        )
        history = [
            TranscriptSegment(
                course_id="c",
                voice_id="v",
                index=0,
                start_ms=206700,
                end_ms=208700,
                text="嗯，魏云清。",
            )
        ]
        decision = RuleIntentAnalyzer().analyze(current, history)
        self.assertEqual(decision.intent_types, (INTENT_STAND_ANSWER,))


class NlpPolicyTests(unittest.TestCase):
    def _analyzer(self):
        class Client:
            def complete(self, **kwargs):
                return (
                    {"intent_types": [INTENT_ANSWER_UNSPECIFIED], "confidence": 0.8},
                    NlpUsage(),
                )

        cache = NlpCache(Path(tempfile.mkdtemp()) / "nlp.sqlite3")
        return PlatformNlpAnalyzer(client=Client(), cache=cache)

    def test_nlp_output_is_mapped_when_current_text_names_student(self) -> None:
        analyzer = self._analyzer()
        segment = TranscriptSegment(
            course_id="c",
            voice_id="v",
            index=0,
            start_ms=254800,
            end_ms=268100,
            text="25×2+25×4，好，朱雨辰，请问你25×2算的是什么？",
        )
        try:
            decision = analyzer.analyze(segment, [])
        finally:
            analyzer.close()
        self.assertEqual(decision.intent_types, (INTENT_STAND_ANSWER,))
        self.assertEqual(analyzer.stats["addressee_mapped"], 1)

    def test_nlp_follow_up_uses_recent_name_context(self) -> None:
        analyzer = self._analyzer()
        history = [
            TranscriptSegment(
                course_id="c",
                voice_id="v",
                index=0,
                start_ms=206700,
                end_ms=208700,
                text="嗯，魏云清。",
            )
        ]
        segment = TranscriptSegment(
            course_id="c",
            voice_id="v",
            index=1,
            start_ms=220900,
            end_ms=224400,
            text="那你25×4算的是什么？",
        )
        try:
            decision = analyzer.analyze(segment, history)
        finally:
            analyzer.close()
        self.assertEqual(decision.intent_types, (INTENT_STAND_ANSWER,))


class ActiveEventRevisionTests(unittest.TestCase):
    def test_late_name_mention_revises_open_event_without_duplicate(self) -> None:
        with tempfile.TemporaryDirectory() as root:
            store = CourseStore(Path(root), "course_demo")
            fsm = EventStateMachine(
                store=store,
                config=RunConfig(merge_gap_ms=5000, no_response_timeout_ms=30000),
            )
            try:
                question = TranscriptSegment(
                    course_id="course_demo",
                    voice_id="v",
                    index=0,
                    start_ms=199200,
                    end_ms=206700,
                    text="150人这样的题要很快口算出来，还有别的练算式方法吗？",
                )
                fsm.handle_segment(
                    question,
                    AnalysisDecision(
                        action=ACTION_CANDIDATE,
                        intent_type=INTENT_ANSWER_UNSPECIFIED,
                        confidence=0.8,
                    ),
                )
                event_id = store.list_events()[0].event_id

                name = TranscriptSegment(
                    course_id="course_demo",
                    voice_id="v",
                    index=1,
                    start_ms=206700,
                    end_ms=208700,
                    text="嗯，魏云清。",
                )
                fsm.handle_segment(name, AnalysisDecision(action=ACTION_NONE))

                events = store.list_events()
                self.assertEqual(len(events), 1)
                self.assertEqual(events[0].event_id, event_id)
                self.assertEqual(
                    events[0].intent_types, [INTENT_STAND_ANSWER]
                )
                self.assertEqual(events[0].revision, 2)
                self.assertEqual(len(events[0].evidence), 2)
            finally:
                store.close()


if __name__ == "__main__":
    unittest.main()

