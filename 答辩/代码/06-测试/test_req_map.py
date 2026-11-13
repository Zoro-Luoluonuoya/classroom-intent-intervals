from __future__ import annotations

import hashlib
import json
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PAGE = ROOT / "docs" / "需求导航图.html"
MANIFEST = re.compile(r'<script type="application/json" id="doc-manifest">(.*?)</script>', re.S)


class ReqMapFreshnessTests(unittest.TestCase):
    """导航图内嵌的是文档快照，最容易出的错是「文档改了、页面还是旧的」。

    生成时把每份文档的内容指纹写进页面；这里重算一遍比对。
    挂了就重跑：python3 scripts/build_req_map.py
    """

    def setUp(self):
        self.assertTrue(PAGE.exists(), "导航图不存在，先跑 python3 scripts/build_req_map.py")
        self.text = PAGE.read_text(encoding="utf-8")
        m = MANIFEST.search(self.text)
        self.assertIsNotNone(m, "页面里找不到 doc-manifest，说明生成脚本没埋指纹")
        self.manifest = json.loads(m.group(1))

    def test_embedded_docs_match_disk(self):
        stale = []
        for rel, digest in self.manifest.items():
            path = ROOT / "docs" / rel
            if not path.exists():
                stale.append((rel, "文件已不存在"))
                continue
            now = hashlib.sha1(path.read_bytes()).hexdigest()[:12]
            if now != digest:
                stale.append((rel, "内容已变"))
        detail = "\n".join(f"  {rel}  {why}" for rel, why in stale)
        self.assertEqual(stale, [], f"导航图内嵌的文档已过期，重跑生成脚本：\n{detail}")

    def test_all_anchors_resolve(self):
        anchors = set(re.findall(r'id="(d-[^"]+)"', self.text))
        hrefs = set(re.findall(r'href="#(d-[^"]+)"', self.text))
        self.assertTrue(hrefs, "页面里没有任何文档锚点")
        self.assertEqual(hrefs - anchors, set(), "存在指向不存在锚点的链接")

    def test_page_covers_all_42_requirements(self):
        rows = re.findall(r'<td class="n">(\d+)</td>', self.text)
        self.assertEqual(len(rows), 42, f"导航表格应有 42 行（38 需求 + 4 交付要求），实际 {len(rows)}")


if __name__ == "__main__":
    unittest.main()
