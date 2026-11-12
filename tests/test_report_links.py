from __future__ import annotations

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REPORTS = [ROOT / "docs" / "reports", ROOT / "答辩" / "reports"]
POINTER = re.compile(r"""href=["'](\.\./需求导航图\.html)#([^"']+)["']""")


class ReportPointerTests(unittest.TestCase):
    """报告里的「看原文」指针必须真的能落到锚点。

    背景：这些报告要指到《最终Prompt》《汇总报告》，靠的是
    `../需求导航图.html#d-05-…`。文档一改名或导航图没重建，指针就静默失效，
    而报告本身不会报错——所以用测试盯住。
    """

    def test_every_pointer_resolves(self):
        checked = 0
        problems = []
        for folder in REPORTS:
            nav = folder.parent / "需求导航图.html"
            if not nav.exists():
                problems.append(f"{nav} 不存在（导航图没生成？）")
                continue
            anchors = set(re.findall(r'id="([^"]+)"', nav.read_text(encoding="utf-8")))
            for page in sorted(folder.glob("*.html")):
                text = page.read_text(encoding="utf-8")
                for _, anchor in POINTER.findall(text):
                    checked += 1
                    if anchor not in anchors:
                        problems.append(f"{page.name} → #{anchor} 在导航图里不存在")
        self.assertGreater(checked, 0, "没有找到任何文件指针，检查报告是否还在")
        self.assertEqual(problems, [], "报告里的文件指针失效：\n" + "\n".join(problems))

    def test_prompt_versions_are_explained(self):
        """每个实际调用模型轮次的报告，都要把 v2/v3/refine-v2/v4 讲清楚。"""
        need = ["nlp-intent-v2", "nlp-intent-v3", "refine-v2", "nlp-intent-v4"]
        page = ROOT / "docs" / "reports" / "17courses-doubao.html"
        text = page.read_text(encoding="utf-8")
        missing = [k for k in need if k not in text]
        self.assertEqual(missing, [], f"17 课报告缺少版本说明：{missing}")


if __name__ == "__main__":
    unittest.main()
