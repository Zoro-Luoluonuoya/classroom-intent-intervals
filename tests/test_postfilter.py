from __future__ import annotations

import unittest

from classroom_intent.models import (
    ACTION_CANDIDATE,
    ACTION_NONE,
    INTENT_ANSWER_UNSPECIFIED,
    AnalysisDecision,
    TranscriptSegment,
)
from classroom_intent.postfilter import (
    is_content_check_question,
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


class ContentCheckTests(unittest.TestCase):
    def test_content_check_question(self) -> None:
        self.assertTrue(
            is_content_check_question(
                "记得下面哪些算式运用了乘法的确律，第一个有没有用？有没有有。"
            )
        )

    def test_ritual_question_is_not_content_check(self) -> None:
        self.assertFalse(is_content_check_question("他说的对不对？我们一起来说一下。"))


class RefineDecisionTests(unittest.TestCase):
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
