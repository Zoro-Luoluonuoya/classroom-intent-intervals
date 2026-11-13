"""极简 Markdown → HTML：只为「把文档内嵌进一个可点的导航页」这一件事。

不追求完整 CommonMark，覆盖本项目文档实际用到的语法：
标题、段落、无序/有序列表、表格、围栏代码、引用块、分隔线、
行内 `code`、**加粗**、[链接](url)。

设计取舍：
- 不引第三方库（仓库不装 markdown），纯标准库，行为可预期；
- 文本先转义再套格式，避免文档里的 < > & 破坏页面；
- 交叉引用交给调用方给的 resolver 决定（能内嵌就内嵌，不能就显示成路径）。
"""

from __future__ import annotations

import html
import re

HEADING = re.compile(r"^(#{1,6})\s+(.*)$")
FENCE = re.compile(r"^\s*```")
HR = re.compile(r"^\s*(---+|\*\*\*+|___+)\s*$")
TABLE_SEP = re.compile(r"^\|[\s:\-|]+\|$")
UL = re.compile(r"^(\s*)[-*+]\s+(.*)$")
OL = re.compile(r"^(\s*)\d+[.)]\s+(.*)$")
COMMENT = re.compile(r"<!--.*?-->", re.S)


def inline(text: str, resolver=None, code_resolver=None, img_resolver=None) -> str:
    """行内格式：先转义，再替换。

    resolver(url)      → 处理 [文本](url) 链接，返回 href 或 None
    code_resolver(ref) → 处理 `行内代码`，若它其实是个文档路径，就变成可点锚点
    """
    out = html.escape(text, quote=False)

    def _img(m):
        alt, src = m.group(1), m.group(2)
        href = img_resolver(src) if img_resolver else None
        if not href:
            href = html.escape(src, quote=True)
        return f'<img alt="{alt}" src="{href}" style="max-width:100%;height:auto">'

    out = re.sub(r"!\[([^\]]*)\]\(([^)]+)\)", _img, out)

    def _code(m):
        label = m.group(1)                 # 已转义，直接输出
        ref = html.unescape(label)         # 解析用原文
        href = code_resolver(ref) if code_resolver else None
        if href:
            return f'<a class="docref" href="{html.escape(href, quote=True)}"><code>{label}</code></a>'
        return f"<code>{label}</code>"

    out = re.sub(r"`([^`]+)`", _code, out)

    def _link(m):
        label, url = m.group(1), m.group(2)
        url = html.unescape(url)
        href = resolver(url) if resolver else url
        if href is None:
            return f"<code>{html.escape(url)}</code>"
        return f'<a href="{html.escape(href, quote=True)}">{label}</a>'

    out = re.sub(r"\[([^\]]+)\]\(([^)\s]+)\)", _link, out)
    out = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", out)
    return out


def _table(rows: list[str], resolver, code_resolver=None, img_resolver=None) -> str:
    def cells(line):
        return [c.strip() for c in line.strip().strip("|").split("|")]

    head = cells(rows[0])
    body = [cells(r) for r in rows[1:]]
    out = ['<div class="tw"><table><thead><tr>']
    out += [f"<th>{inline(c, resolver, code_resolver, img_resolver)}</th>" for c in head]
    out.append("</tr></thead><tbody>")
    for r in body:
        out.append("<tr>" + "".join(f"<td>{inline(c, resolver, code_resolver, img_resolver)}</td>" for c in r) + "</tr>")
    out.append("</tbody></table></div>")
    return "".join(out)


def md_to_html(text: str, resolver=None, code_resolver=None, img_resolver=None) -> str:
    text = COMMENT.sub("", text)
    lines = text.split("\n")
    out: list[str] = []
    i, n = 0, len(lines)
    in_code = False

    while i < n:
        line = lines[i]
        raw = line.rstrip("\n")

        if FENCE.match(raw):
            out.append("</code></pre>" if in_code else '<pre class="code"><code>')
            in_code = not in_code
            i += 1
            continue
        if in_code:
            out.append(html.escape(raw))
            i += 1
            continue

        if not raw.strip():
            i += 1
            continue

        m = HEADING.match(raw)
        if m:
            lvl = min(len(m.group(1)) + 1, 6)  # 文档 h1 → 页面 h2
            out.append(f"<h{lvl}>{inline(m.group(2), resolver, code_resolver, img_resolver)}</h{lvl}>")
            i += 1
            continue

        if HR.match(raw):
            out.append("<hr>")
            i += 1
            continue

        if raw.lstrip().startswith("|") and i + 1 < n and TABLE_SEP.match(lines[i + 1].strip()):
            rows = [raw]          # 表头
            i += 2                # 跳过表头与分隔行
            while i < n and lines[i].lstrip().startswith("|"):
                rows.append(lines[i])
                i += 1
            out.append(_table(rows, resolver, code_resolver, img_resolver))
            continue

        if raw.lstrip().startswith(">"):
            buf = []
            while i < n and lines[i].lstrip().startswith(">"):
                buf.append(lines[i].lstrip()[1:].lstrip())
                i += 1
            out.append("<blockquote>" + md_to_html("\n".join(buf), resolver, code_resolver, img_resolver) + "</blockquote>")
            continue

        if UL.match(raw) or OL.match(raw):
            ordered = bool(OL.match(raw)) and not UL.match(raw)
            tag = "ol" if ordered else "ul"
            out.append(f"<{tag}>")
            while i < n:
                mu = UL.match(lines[i])
                mo = OL.match(lines[i])
                if not (mu or mo):
                    break
                indent = len((mu or mo).group(1))
                body = (mu or mo).group(2)
                if indent >= 2:
                    out.append(f'<li class="sub">{inline(body, resolver, code_resolver, img_resolver)}</li>')
                else:
                    out.append(f"<li>{inline(body, resolver, code_resolver, img_resolver)}</li>")
                i += 1
            out.append(f"</{tag}>")
            continue

        # 段落：连续非空行合并，行内换行保留（中文文档常靠换行断句）
        buf = []
        while i < n and lines[i].strip() and not (
            FENCE.match(lines[i])
            or HEADING.match(lines[i])
            or HR.match(lines[i])
            or lines[i].lstrip().startswith(("|", ">"))
            or UL.match(lines[i])
            or OL.match(lines[i])
        ):
            buf.append(lines[i].strip())
            i += 1
        out.append("<p>" + "<br>".join(inline(b, resolver, code_resolver, img_resolver) for b in buf) + "</p>")

    if in_code:
        out.append("</code></pre>")
    return "\n".join(out)
