from __future__ import annotations

import unittest

from classroom_intent.boundaries import starts_new_interaction


class NewInteractionCueTests(unittest.TestCase):
    def test_explicit_new_question_cues(self) -> None:
        for text in (
            "下一题下面哪些算式是正确的",
            "用自己的话来总结一下，你发现了什么问题？",
            "150人这样的题要很快口算出来，还有别的练算式方法吗？",
            "第二题有没有没没有有有",
            "每一组要种什棵树？每棵树浇两桶水。",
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


if __name__ == "__main__":
    unittest.main()

