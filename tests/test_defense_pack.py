from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from scripts import check_defense_pack as cdp


class DefensePackTests(unittest.TestCase):
    """答辩包里不许出现「内部话术」。

    起因：汇总报告 §5 写过「建议按以下顺序推进」「汇报时分开写」「凭据只在本机 .env」，
    这些在项目内部正常，但对着评审念就是不合适的。改成机械检查 + 单测，避免再漏。
    """

    def test_pack_has_no_internal_wording(self):
        hits = cdp.scan()
        detail = "\n".join(f"{f}:{ln}  「{w}」 — {why}" for f, ln, w, why, _, _ in hits)
        self.assertEqual(hits, [], f"答辩包里还有内部话术：\n{detail}")

    def test_detects_internal_phrasing(self):
        with tempfile.TemporaryDirectory() as tmp:
            pack = Path(tmp)
            (pack / "a.md").write_text(
                "建议按以下顺序推进：\n合规声明：凭据只在本机 `.env`。\n",
                encoding="utf-8",
            )
            hits = cdp.scan(pack)
            words = {w for _, _, w, _, _, _ in hits}
            self.assertIn("建议按以下顺序", words)
            self.assertIn(".env", words)

    def test_detects_pending_status(self):
        with tempfile.TemporaryDirectory() as tmp:
            pack = Path(tmp)
            (pack / "b.md").write_text("| Q1 | 交付形态 | A | 待定 |\n", encoding="utf-8")
            self.assertTrue(cdp.scan(pack))


if __name__ == "__main__":
    unittest.main()
