from __future__ import annotations

import unittest

from scripts.md_html import md_to_html


class MarkdownToHtmlTests(unittest.TestCase):
    """导航图靠这个转换器把 md 内嵌成 HTML，坏了页面就会错乱，所以盯住几处关键语法。"""

    def test_table_keeps_header_and_escapes(self):
        md = "| A | B |\n| --- | ---: |\n| <x> | **b** |\n"
        out = md_to_html(md)
        self.assertIn("<th>A</th>", out)
        self.assertIn("&lt;x&gt;", out)
        self.assertIn("<b>b</b>", out)

    def test_code_block_is_escaped_not_executed(self):
        md = "```html\n<script>alert(1)</script>\n```\n"
        out = md_to_html(md)
        self.assertIn("&lt;script&gt;", out)
        self.assertNotIn("<script>", out)

    def test_inline_code_keeps_literal_text(self):
        out = md_to_html("见 `a < b` 结束\n")
        self.assertIn("<code>a &lt; b</code>", out)

    def test_code_resolver_turns_doc_path_into_anchor(self):
        out = md_to_html("见 `docs/01-方案/spec.md`", code_resolver=lambda ref: "#d-x")
        self.assertIn('href="#d-x"', out)
        self.assertIn("<code>docs/01-方案/spec.md</code>", out)

    def test_heading_levels_shift_down(self):
        out = md_to_html("# 一级\n")
        self.assertIn("<h2>一级</h2>", out)


    def test_image_becomes_data_uri_with_resolver(self):
        md = "![流程图](代码流程图.svg)\n"
        out = md_to_html(md, img_resolver=lambda src: "data:image/svg+xml;base64,AAAA")
        self.assertIn('<img alt="流程图" src="data:image/svg+xml;base64,AAAA"', out)

    def test_image_without_resolver_keeps_src(self):
        md = "![图](a.svg)\n"
        out = md_to_html(md)
        self.assertIn('<img alt="图" src="a.svg"', out)

if __name__ == "__main__":
    unittest.main()
