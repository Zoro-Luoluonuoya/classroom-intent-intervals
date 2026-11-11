from __future__ import annotations

import unittest

from classroom_intent.models import (
    ACTION_CANDIDATE,
    ACTION_NONE,
    INTENT_ANSWER_UNSPECIFIED,
    INTENT_HAND_RAISE,
    INTENT_STAND_ANSWER,
)
from classroom_intent.rules import analyze_text, is_non_target_short, should_consult_model


class RuleAnalyzerTests(unittest.TestCase):
    def assert_types(self, text: str, expected) -> None:
        decision = analyze_text(text)
        self.assertEqual(decision.action, ACTION_CANDIDATE)
        self.assertEqual(decision.intent_types, tuple(expected))

    def test_explicit_hand_raise(self) -> None:
        self.assert_types("会的同学请举手回答", [INTENT_HAND_RAISE])
        self.assert_types("想到答案的把手举起来", [INTENT_HAND_RAISE])

    def test_explicit_stand_answer(self) -> None:
        self.assert_types("请起立回答这个问题", [INTENT_STAND_ANSWER])
        self.assert_types("你站起来说说你的想法", [INTENT_STAND_ANSWER])

    def test_unspecified_answer_invite(self) -> None:
        self.assert_types("谁来回答这个问题？", [INTENT_ANSWER_UNSPECIFIED])
        self.assert_types("请你来说说你的想法", [INTENT_ANSWER_UNSPECIFIED])

    def test_compound_instruction_is_multilabel(self) -> None:
        self.assert_types(
            "请起立并举手回答", [INTENT_HAND_RAISE, INTENT_STAND_ANSWER]
        )

    def test_greeting_routine_and_exclusion(self) -> None:
        for text in (
            "上课起立，老师好",
            "同学们请坐下",
            "要去上厕所的同学举手",
            "请站起来拿一下书",
            "大家安静一下",
            "这道题对不对？",
            "举手之劳，不用客气",
        ):
            with self.subTest(text=text):
                self.assertEqual(analyze_text(text).action, ACTION_NONE)

    def test_exclusion_in_one_clause_does_not_kill_another(self) -> None:
        self.assert_types("大家安静一下，请举手回答", [INTENT_HAND_RAISE])

    def test_empty_text(self) -> None:
        self.assertEqual(analyze_text("   ").action, ACTION_NONE)


class ModelGateTests(unittest.TestCase):
    def test_question_forms_reach_model_without_answer_keyword(self) -> None:
        for text in (
            "王一翔，我问你，请问你的4+2算的是什么？",
            "朱雨辰，请问你25×2算的是什么？",
            "严文俊，对还是不对？",
            "你发现有什么特点，区和？",
            "一共有多少名同学来参加这次的活动呢？",
        ):
            with self.subTest(text=text):
                self.assertTrue(should_consult_model(text))

    def test_v3_gate_accepts_question_without_pronoun(self) -> None:
        text = "比如说加法的交换律和结合律，他们都是什么？"
        self.assertFalse(should_consult_model(text, "v2"))
        self.assertTrue(should_consult_model(text, "v3"))

    def test_short_fragment_does_not_trigger(self) -> None:
        self.assertFalse(should_consult_model("在什么？", "v3"))
        self.assertTrue(should_consult_model("怎么说？", "v3"))

    def test_management_and_routine_stay_out(self) -> None:
        for text in (
            "大家安静一下",
            "请把书翻到第25页",
            "上课起立，老师好",
            "要去上厕所的同学举手",
            "请站起来拿一下书",
        ):
            with self.subTest(text=text):
                self.assertFalse(should_consult_model(text))


class NonTargetShortTests(unittest.TestCase):
    def test_ritual_and_choral_short_segments(self) -> None:
        self.assertTrue(is_non_target_short("能口算出来了吗？可以了吧？"))
        self.assertTrue(is_non_target_short("对的是吗？好，我们一起来说一下。"))

    def test_real_tag_or_long_mixed_segment_is_kept(self) -> None:
        self.assertFalse(is_non_target_short("对不对？"))
        self.assertFalse(
            is_non_target_short(
                "他说的对不对？我们一起来把他的话说一下。一个数乘两个数的和等于这个数分别乘这两个数再相加。"
            )
        )


class ClassroomAffairExclusionTests(unittest.TestCase):
    def test_completion_help_discipline_and_pair_task_are_not_invites(self) -> None:
        for text in (
            "已经说完的同学可以举手示意一下黄老师了啊。",
            "在哪你不会的举手问。",
            "我来举手的时候不要说话。",
            "摘出那个相关的词语之后，从这两个人互相开始说一说。",
        ):
            with self.subTest(text=text):
                self.assertEqual(analyze_text(text).action, ACTION_NONE)

    def test_real_hand_invitation_is_not_over_suppressed(self) -> None:
        for text in ("会的同学请举手回答", "不会的同学请举手回答", "想到答案的把手举起来"):
            with self.subTest(text=text):
                self.assertEqual(analyze_text(text).action, ACTION_CANDIDATE)
