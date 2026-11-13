from __future__ import annotations

import unittest

from classroom_intent.models import (
    ACTION_CANDIDATE,
    ACTION_NONE,
    INTENT_ANSWER_UNSPECIFIED,
    INTENT_HAND_RAISE,
    INTENT_STAND_ANSWER,
    AnalysisDecision,
    TranscriptSegment,
)
from classroom_intent.postfilter import (
    is_content_check_question,
    is_feedback_lead,
    is_task_instruction,
    is_teacher_talk_only,
    refine_decision,
)


def _segment(text: str, start_ms: int = 0, end_ms: int = 5000) -> TranscriptSegment:
    return TranscriptSegment("course", "v", 1, start_ms, end_ms, text)


class TeacherTalkOnlyTests(unittest.TestCase):
    def test_feedback_confirmation_and_choral_are_suppressed(self) -> None:
        for text in (
            "啊对啊，扎实一点吗。",
            "理解了吗？",
            "他说的对不对？我们一起来把他的话说一下。一个数乘两个数的和等于这个数分别乘这两个数再相加。",
            "对了，好，那我们把它算出来，25×2。",
            "不太确定，我们来看一下，比如说有在哪里，右手啊25×12。",
        ):
            with self.subTest(text=text):
                self.assertTrue(is_teacher_talk_only(text))

    def test_real_invitation_is_kept(self) -> None:
        for text in (
            "那你25×4算的是什么？",
            "125×8+425×2+125×2好用，乘法分配率说一下。",
            "好，我们一起来说一下，谁来说？",
        ):
            with self.subTest(text=text):
                self.assertFalse(is_teacher_talk_only(text))


class FeedbackLeadTests(unittest.TestCase):
    def test_strong_acknowledgement_is_feedback(self) -> None:
        for text in ("对了，好，那我们把它算出来。", "是的，请坐。", "对啊，就是这样。"):
            with self.subTest(text=text):
                self.assertTrue(is_feedback_lead(text))

    def test_generic_transition_is_not_feedback(self) -> None:
        for text in ("好，那我们来算一下。", "好的，下一题。", "嗯，我们来看。"):
            with self.subTest(text=text):
                self.assertFalse(is_feedback_lead(text))


class ClassroomAffairPostfilterTests(unittest.TestCase):
    def test_completion_restatement_management_and_help_are_suppressed(self) -> None:
        for text in (
            "是吧，诶米糕圈好了吗。",
            "需要种子、农具、肥料、水，好大米怎么来的已经知道了啊。",
            "怎么了看见？",
            "我来举手的时候不要说话。",
            "在哪你不会的举手问。",
            "摘出那个相关的词语之后，从这两个人互相开始说一说。",
            "谁？为什么嘴巴控制不住？好的人，请你举手示意一下我，嗯？",
            "来嗯，节奏快一点，不拖音。预备读6前鼻音，再来一次预备读面粉很好。",
            "今天走进第六课，一起来读一读题目6，预备读。",
        ):
            with self.subTest(text=text):
                self.assertTrue(is_teacher_talk_only(text))

    def test_real_invitation_still_passes_after_new_filters(self) -> None:
        for text in (
            "会的同学请举手回答",
            "不会的同学请举手回答",
            "你来说说看，这个答案是怎么来的？",
            "谁来回答这个问题？",
            "我们一起来读一读，谁来说说这句话是什么意思？",
            "接下来请你来回答第四题。",
            "接下来第四题，谁来回答？",
        ):
            with self.subTest(text=text):
                self.assertFalse(is_teacher_talk_only(text))

    def test_task_instruction_and_confirmation_are_suppressed(self) -> None:
        for text in (
            "你呢，根据左边的算式写出右边的算式吗？第一个。",
            "是不是就等于这个数去乘它的和的等于多少吗？",
            "现在开始写三行本上我给你写了定真的，你要听啊。",
            "大概的写的对吗？",
            "好，接下来请你来继续啊第四题。",
        ):
            with self.subTest(text=text):
                self.assertTrue(is_teacher_talk_only(text))

    def test_late_task_instruction_does_not_swallow_earlier_interaction(self) -> None:
        text = (
            "这个相不相等相等相等吗？是不是105个减5个再乘265？"
            "没有没有，运用了什么？接下来请你拿出单行本，我再提醒你们一次。"
        )
        self.assertFalse(is_task_instruction(text))
        self.assertFalse(is_teacher_talk_only(text))


class ContentCheckTests(unittest.TestCase):
    def test_content_check_question(self) -> None:
        self.assertTrue(
            is_content_check_question(
                "记得下面哪些算式运用了乘法的确律，第一个有没有用？有没有有。"
            )
        )
        self.assertTrue(is_content_check_question("我觉得这一题有没有运用？"))

    def test_ritual_question_is_not_content_check(self) -> None:
        self.assertFalse(is_content_check_question("他说的对不对？我们一起来说一下。"))


class RefineDecisionTests(unittest.TestCase):
    def test_named_response_drops_inherited_hand_label(self) -> None:
        decision = AnalysisDecision(
            action=ACTION_CANDIDATE,
            intent_types=(INTENT_HAND_RAISE, INTENT_ANSWER_UNSPECIFIED),
            confidence=0.9,
        )
        refined = refine_decision(
            _segment("好，我请天亮你来把你的答案读一次。"), decision
        )
        self.assertEqual(refined.action, ACTION_CANDIDATE)
        self.assertEqual(refined.intent_types, (INTENT_STAND_ANSWER,))

    def test_candidate_feedback_becomes_none(self) -> None:
        decision = AnalysisDecision(
            action=ACTION_CANDIDATE,
            intent_types=(INTENT_ANSWER_UNSPECIFIED,),
            confidence=0.8,
        )
        refined = refine_decision(_segment("啊对啊，扎实一点吗。"), decision)
        self.assertEqual(refined.action, ACTION_NONE)

    def test_empty_content_check_is_recovered(self) -> None:
        refined = refine_decision(
            _segment("记得下面哪些算式运用了乘法的确律，第一个有没有用？"),
            AnalysisDecision(),
        )
        self.assertEqual(refined.action, ACTION_CANDIDATE)
        self.assertEqual(refined.intent_types, (INTENT_ANSWER_UNSPECIFIED,))


if __name__ == "__main__":
    unittest.main()
