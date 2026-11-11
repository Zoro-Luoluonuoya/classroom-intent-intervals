from __future__ import annotations

import unittest

from classroom_intent.boundaries import (
    continues_same_interaction,
    event_start_offset,
    starts_new_interaction,
    starts_new_question_round,
)


class NewInteractionCueTests(unittest.TestCase):
    def test_explicit_new_question_cues(self) -> None:
        for text in (
            "下一题下面哪些算式是正确的",
            "用自己的话来总结一下，你发现了什么问题？",
            "150人这样的题要很快口算出来，还有别的练算式方法吗？",
            "第二题有没有没没有有有",
            "每一组要种什棵树？每棵树浇两桶水。",
            "你们找的是这句吗？是是吧，来，我请个人再来读一次。",
        ):
            with self.subTest(text=text):
                self.assertTrue(starts_new_interaction(text))

    def test_question_restatement_has_no_cue(self) -> None:
        for text in (
            "那你25×4算的是什么？",
            "对不对？",
            "在哪里存在的分配率？黄一中。",
            "我们班每一组有4个人，两个人负责浇水。",
        ):
            with self.subTest(text=text):
                self.assertFalse(starts_new_interaction(text))


class NewQuestionRoundTests(unittest.TestCase):
    def test_content_question_at_segment_start_starts_new_round(self) -> None:
        for text in (
            "一共有多少个人去抬水浇树？25个组嘛。",
            "什么是乘法分配律？",
            "哪些算式是正确的？",
            "后面再乘4，这跟刚刚有什么区别啊？",
        ):
            with self.subTest(text=text):
                self.assertTrue(starts_new_question_round(text))

    def test_continuation_or_same_task_reference_does_not_split(self) -> None:
        for text in (
            "还有多少个人？",
            "那我们再算一遍，可以吗？",
            "他这个题怎么做？",
            "对不对？",
            "25×4算的是什么？",
        ):
            with self.subTest(text=text):
                self.assertFalse(starts_new_question_round(text))


class EventStartOffsetTests(unittest.TestCase):
    def test_explanation_before_question_is_trimmed(self) -> None:
        text = (
            "一个是不能乘两个数的，和等于这个数分别乘这两个数再相加，"
            "这叫做乘法分配率。好，那可以用字母表示吗？用字母表示啊，孙梦洁。"
        )
        offset = event_start_offset(text)
        self.assertIsNotNone(offset)
        self.assertGreater(offset, 0.5)
        self.assertLess(offset, 0.9)

    def test_segment_starting_with_question_is_not_trimmed(self) -> None:
        for text in (
            "那这样的两句话你还可以怎么说呢？比如说，第一句啊……",
            "下一题下面哪些算式是正确的第一题。",
            "12的十位1去分别乘25，对不对？所以这个50是怎么来的？",
        ):
            with self.subTest(text=text):
                self.assertIsNone(event_start_offset(text))


class RelayCueTests(unittest.TestCase):
    def test_restatement_is_same_interaction(self) -> None:
        self.assertTrue(continues_same_interaction("再说一遍，A×B减的。"))


if __name__ == "__main__":
    unittest.main()

