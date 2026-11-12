from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from scripts import check_doc_links as cl


class DocLinkTests(unittest.TestCase):
    """文档引用必须能解析到真实文件。

    背景：docs/ 拆进分类子目录后，出现过 `docs/汇总报告.md`（旧路径）和
    `05-验收与交付 / 汇总报告.md`（半截路径）两类漏改。此测试与
    `scripts/check_doc_links.py` 同源，`unittest discover` 即会拦住回归。

    改文档后如果这条挂了，先跑 `python3 scripts/check_doc_links.py` 看具体哪一行。
    """

    def test_repo_has_no_broken_doc_links(self):
        total, problems = cl.check()
        self.assertGreater(total, 300, "引用数量异常，可能扫描逻辑坏了")
        detail = "\n".join(
            f"{f}:{lineno}  {ref} → {reason}（应写 {sug}）" for f, lineno, ref, sug, reason in problems
        )
        self.assertEqual(problems, [], f"存在无法解析的文档引用：\n{detail}")

    def test_flags_old_flat_path_under_docs_root(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "docs" / "05-验收与交付").mkdir(parents=True)
            (root / "docs" / "05-验收与交付" / "汇总报告.md").write_text("x", encoding="utf-8")
            (root / "docs" / "01-方案").mkdir(parents=True)
            (root / "docs" / "01-方案" / "a.md").write_text("见 `docs/汇总报告.md`", encoding="utf-8")
            original = cl.ROOT
            cl.ROOT = root
            try:
                _, problems = cl.check(root)
            finally:
                cl.ROOT = original
            self.assertEqual(len(problems), 1)
            self.assertIn("docs 根下已无此文件", problems[0][4])

    def test_flags_shorthand_pointing_to_missing_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "docs" / "01-方案").mkdir(parents=True)
            (root / "docs" / "01-方案" / "a.md").write_text(
                "见 `05-验收与交付 / 不存在的文件.md`", encoding="utf-8"
            )
            original = cl.ROOT
            cl.ROOT = root
            try:
                _, problems = cl.check(root)
            finally:
                cl.ROOT = original
            self.assertEqual(len(problems), 1)
            self.assertIn("半截路径/目标不存在", problems[0][4])

    def test_accepts_valid_full_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "docs" / "05-验收与交付").mkdir(parents=True)
            (root / "docs" / "05-验收与交付" / "汇总报告.md").write_text("x", encoding="utf-8")
            (root / "docs" / "01-方案").mkdir(parents=True)
            (root / "docs" / "01-方案" / "a.md").write_text(
                "见 `docs/05-验收与交付/汇总报告.md`", encoding="utf-8"
            )
            original = cl.ROOT
            cl.ROOT = root
            try:
                total, problems = cl.check(root)
            finally:
                cl.ROOT = original
            self.assertEqual(total, 1)
            self.assertEqual(problems, [])

    def test_flags_missing_category_dir(self):
        """`docs/S5-*`、`docs/parallel-*` 这类漏了类别目录的写法必须被拦。"""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "docs" / "01-方案").mkdir(parents=True)
            (root / "docs" / "01-方案" / "a.md").write_text(
                "见 `docs/S5-*` 与 `docs/parallel-*`", encoding="utf-8"
            )
            original = cl.ROOT
            cl.ROOT = root
            try:
                _, problems = cl.check(root)
            finally:
                cl.ROOT = original
            self.assertEqual(len(problems), 2)
            self.assertTrue(all("docs 下无此目录" == p[4] for p in problems))


if __name__ == "__main__":
    unittest.main()
