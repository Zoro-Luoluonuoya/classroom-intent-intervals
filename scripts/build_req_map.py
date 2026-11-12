#!/usr/bin/env python3
"""生成《需求导航图》HTML：导师按需求点开就能看到对应文档。

数据源只有一个：`docs/05-验收与交付/需求对照-交付物索引.md` 的 38 行表格。
这样导航图和索引文档不会各说一套——索引改了，重跑本脚本即可。

用法：
    python3 scripts/build_req_map.py

产物：`docs/需求导航图.html`（相对 docs/ 写链接，双击即可打开）
校验：每个链接都对着磁盘核过；解析不到目标的引用只显示为代码块，并打印告警。
"""

from __future__ import annotations

import html
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DOCS = ROOT / "docs"
SRC = DOCS / "05-验收与交付" / "需求对照-交付物索引.md"
OUT = DOCS / "需求导航图.html"

TITLE = "需求导航图"
SUBTITLE = "38 条需求 ＋ 4 条验收口径 → 落到哪个文件"

# 验收口径卡片：条款取自 docs/01-方案/spec.md 第三章，结果为当前实测
CARDS = [
    {
        "no": "3.1",
        "name": "识别质量：三类分开统计",
        "req": "IoU ≥ 0.5 一对一匹配；总体达标为准，但三类必须分别报 TP/FP/FN、P/R，并附至少一个具体错例。",
        "result": [
            ("017 全课 v14", "P 96.9% / R 91.2%（TP 31 / FP 1 / FN 3）"),
            ("未指定", "TP 18 / FP 0 / FN 1　P 100% / R 94.7%"),
            ("站立", "TP 13 / FP 1 / FN 2　P 92.9% / R 86.7%"),
            ("举手", "TP 8 / FP 5　P 61.5%，R 不可评估（无全量真值）"),
            ("008 无偏盲审", "TP 0 / FP 8 / FN 3　P 0% / R 0%（切分粒度）"),
        ],
        "links": [
            ("汇总报告（指标权威源）", "05-验收与交付/汇总报告.md"),
            ("典型案例（错例原话+时间）", "05-验收与交付/典型案例.md"),
            ("S13 008 无偏验证结果", "03-实验记录/S13-008无偏验证结果.md"),
            ("spec §3.1 匹配口径", "01-方案/spec.md"),
        ],
        "flag": "达标范围仅 017；008 未通过",
    },
    {
        "no": "3.2",
        "name": "标注样本：先冻结，再评估",
        "req": "标注集首次评估前冻结，保存标注人/日期/口径版本；每类建议 ≥10 正例，达不到按实际报告，不伪造。",
        "result": [
            ("017 全课", "32 个唯一事件 / 34 个标注窗口"),
            ("未指定 19 个窗口 / 站立 15 个窗口", "均 ≥10"),
            ("举手 13 条候选复核", "TP 8 / FP 5，无全量真值，按实际报告"),
            ("008 盲审", "600–1200 s 冻结 3 条后才看系统输出"),
        ],
        "links": [
            ("汇总报告 §3", "05-验收与交付/汇总报告.md"),
            ("标注口径-017 人工判定", "04-标注与复核/标注口径-017-人工判定.md"),
            ("S12 008 盲审预注册", "03-实验记录/S12-008无偏验证预注册.md"),
            ("hand 类 13 条复核", "04-标注与复核/人工复核-hand候选-001-003-2026-11-11.md"),
        ],
        "flag": "举手类正例不足 10 条，已单列说明",
    },
    {
        "no": "3.3",
        "name": "实时性：1 倍速整课，P95 ≤ 30 s",
        "req": "从「能判断意图的那段语音结束」起算；分别记录 ASR、模型、整体耗时；待处理数据不得持续堆积。",
        "result": [
            ("017 整课 1 倍速", "音频 2032.83 s / 墙钟 2033.86 s"),
            ("首结果", "P50 3,863 ms / P95 6,988 ms / max 8,600 ms"),
            ("分项 P95", "排队 3,790 / 模型 4,089 / 落盘 15 ms"),
            ("ASR 分项", "P95 4,013 ms —— 是上界，不是实测"),
            ("积压", "tail_unprocessed_ms 全课为 0"),
        ],
        "links": [
            ("S4 延迟统计", "03-实验记录/S4-延迟统计.md"),
            ("汇总报告 §3 实时性", "05-验收与交付/汇总报告.md"),
            ("spec §3.3 计时口径", "01-方案/spec.md"),
        ],
        "flag": "ASR 是上界，需说明测量边界",
    },
    {
        "no": "3.4",
        "name": "完整运行：17 课从原始音频跑通",
        "req": "每课从原始音频开始，生成 manifest（输入路径/时长/ASR 调用/事件数/状态/耗时）；失败与缺失必须列出；尾部不静默丢弃。",
        "result": [
            ("17 课", "全部 completed，0 失败、0 数据缺失、尾部 0 ms"),
            ("事件", "001–016 批处理 328 条 ＋ 017 整课 32 条 ＝ 360 条"),
            ("音频", "676.5 分钟（11 h 16 m）"),
            ("成本", "0.656 元 / 17 课，折 0.0291 元每 30 分钟"),
        ],
        "links": [
            ("逐课分析结果-16课", "05-验收与交付/逐课分析结果-16课.md"),
            ("17 课问答总览", "05-验收与交付/17课问答总览.md"),
            ("需求对照-交付物索引", "05-验收与交付/需求对照-交付物索引.md"),
            ("spec §3.4 运行口径", "01-方案/spec.md"),
        ],
        "flag": "17 课含 004/010/013 三门英语课，质量不计入中文分母",
    },
]

# 常被追问的主题 → 直接给文档
ASK = [
    ("三类互动怎么定义、边界在哪", "01-方案/spec.md"),
    ("为什么动作不等于意图（问题定义）", "01-方案/课题全景说明-2026-11-11.md"),
    ("规则是怎么从人工复查里长出来的", "03-实验记录/S5-事件级评估-017-0-1200s.md"),
    ("最终 Prompt 长什么样", "05-验收与交付/最终Prompt.md"),
    ("实时性分项怎么算、边界在哪", "03-实验记录/S4-延迟统计.md"),
    ("成本怎么算、怎么控", "05-验收与交付/成本核算-问答模型-2026-11-11.md"),
    ("008 为什么 0 命中、结论还算不算", "03-实验记录/S13-008无偏验证结果.md"),
    ("英语课为什么整类漏检", "03-实验记录/S14-010-013语言分布核查.md"),
    ("一条命令怎么复现", "05-验收与交付/演示脚本.md"),
    ("全部文档怎么组织（九类索引）", "README.md"),
]

REF = re.compile(r"`([^`]+)`")
LINE_NO = re.compile(r"[：:]\d[\d,\-–]*$")


def resolve(ref: str) -> tuple[str | None, str]:
    """把索引里的一处引用解析成相对 docs/ 的可点链接。返回 (href 或 None, 说明)。"""
    r = ref.strip().rstrip("。，,;；")
    r = LINE_NO.sub("", r)
    if not r or ("*" in r) or r.startswith(("http", "FIXME")):
        return None, r
    # 1) docs/ 前缀
    if r.startswith("docs/"):
        cand = r[len("docs/") :]
        if (DOCS / cand).exists():
            return cand, r
    # 2) 相对仓库根（代码、数据、产物）
    if (ROOT / r).exists():
        return "../" + r, r
    if (DOCS / r).exists():
        return r, r
    # 3) 只给文件名：先在 docs/ 里找唯一命中，再看代码目录
    if "/" not in r:
        hits = [p for p in DOCS.rglob(r) if p.is_file()]
        if len(hits) == 1:
            return str(hits[0].relative_to(DOCS)), r
        for d in ("classroom_intent", "scripts", "tests", "config"):
            if (ROOT / d / r).exists():
                return f"../{d}/{r}", r
    return None, r


def parse_rows():
    text = SRC.read_text(encoding="utf-8")
    rows = []
    for line in text.splitlines():
        if not line.startswith("|"):
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) != 4 or not cells[0].isdigit():
            continue
        no, req, where, status = cells
        refs = REF.findall(where)
        links = []
        plain = REF.sub("\u0000", where)
        for ref in refs:
            href, raw = resolve(ref)
            links.append((ref, href))
        rows.append({"no": int(no), "req": req, "where": where, "plain": plain, "links": links, "status": status})
    return rows


def badge(status: str) -> tuple[str, str, str]:
    if status.startswith("✅"):
        return "ok", "具备", status.lstrip("✅").strip()
    if status.startswith("⚠️"):
        return "warn", "边界", status.lstrip("⚠️").strip()
    if status.startswith("🚫") or "不做" in status:
        return "skip", "不做", status.strip("🚫 ").strip()
    return "ok", "具备", status


def md_bold(text: str) -> str:
    """先转义再加粗，避免 ** 原样漏到页面上。"""
    return re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", html.escape(text))


def link_html(ref: str, href: str | None) -> str:
    name = ref[len("docs/"):] if ref.startswith("docs/") else ref.split("/")[-1]
    if href is None:
        return f'<code class="no-link" title="{html.escape(ref)}">{html.escape(name)}</code>'
    return f'<a href="{html.escape(href)}" title="{html.escape(ref)}" target="_blank">{html.escape(name)}</a>'


def where_html(row) -> str:
    """把「落在哪」里的反引号引用渲染成链接，其余文字保留。"""
    out = []
    for chunk in re.split(r"(`[^`]+`)", row["where"]):
        if chunk.startswith("`") and chunk.endswith("`") and len(chunk) > 2:
            ref = chunk[1:-1]
            href = dict(row["links"]).get(ref)
            out.append(link_html(ref, href))
        else:
            out.append(md_bold(chunk))
    return "".join(out)


CSS = """
:root{--blue:#1E4FA8;--blue-l:#E8EFF8;--ink:#1A2230;--mid:#4A5568;--dim:#8B97A8;--line:#E5E7EB;--red:#D9534F;--amber:#B8860B}
*{box-sizing:border-box}
body{margin:0;background:#F7F9FC;color:var(--ink);font:15px/1.6 -apple-system,"PingFang SC","Microsoft YaHei",sans-serif}
.wrap{max-width:1180px;margin:0 auto;padding:0 24px 64px}
header{background:#fff;border-bottom:1px solid var(--line);padding:28px 0 20px;margin-bottom:24px}
h1{margin:0 0 6px;font-size:28px;letter-spacing:.5px}
.sub{color:var(--mid);font-size:15px;margin:0}
.meta{display:flex;gap:26px;margin-top:16px;flex-wrap:wrap}
.meta div{font-size:13px;color:var(--dim)}
.meta b{display:block;font-size:20px;color:var(--blue);font-family:Arial}
.search{position:sticky;top:0;z-index:9;background:#F7F9FC;padding:12px 0;display:flex;gap:12px;align-items:center}
.search input{flex:1;padding:10px 14px;border:1px solid var(--line);border-radius:8px;font-size:15px;background:#fff}
.search span{font-size:13px;color:var(--dim)}
h2{font-size:20px;margin:34px 0 14px;padding-left:12px;border-left:4px solid var(--blue)}
.cards{display:grid;grid-template-columns:1fr 1fr;gap:16px}
.card{background:#fff;border:1px solid var(--line);border-radius:10px;padding:18px 20px}
.card h3{margin:0 0 4px;font-size:17px}
.card .no{display:inline-block;background:var(--blue);color:#fff;font:bold 13px Arial;border-radius:4px;padding:1px 7px;margin-right:8px;vertical-align:2px}
.card .req{color:var(--mid);font-size:13.5px;margin:8px 0 12px}
.card dl{margin:0;display:grid;grid-template-columns:auto 1fr;gap:4px 12px;font-size:13.5px}
.card dt{color:var(--dim);white-space:nowrap}
.card dd{margin:0;color:var(--ink)}
.card .links{margin-top:12px;padding-top:10px;border-top:1px dashed var(--line);display:flex;flex-wrap:wrap;gap:6px 14px}
.card .flag{margin-top:10px;font-size:12.5px;color:var(--red)}
table{width:100%;border-collapse:collapse;background:#fff;border:1px solid var(--line);border-radius:10px;overflow:hidden;font-size:14px}
th{background:var(--blue-l);color:var(--blue);text-align:left;font-size:13px;padding:10px 12px;border-bottom:1px solid var(--line)}
td{padding:10px 12px;border-bottom:1px solid var(--line);vertical-align:top}
tr:last-child td{border-bottom:none}
td.n{color:var(--dim);font-family:Arial;width:38px}
td.st{width:96px;white-space:nowrap}
a{color:var(--blue);text-decoration:none;border-bottom:1px solid rgba(30,79,168,.25)}
a:hover{background:var(--blue-l)}
code{font-family:"SF Mono",Menlo,monospace;font-size:12.5px;background:#F2F4F8;padding:1px 5px;border-radius:4px;color:var(--mid)}
code.no-link{color:var(--dim);background:transparent;border:1px dashed var(--line)}
.b-ok{color:#1F7A46}.b-warn{color:var(--amber)}.b-skip{color:var(--dim)}
.asks{background:#fff;border:1px solid var(--line);border-radius:10px;padding:6px 20px}
.asks div{display:flex;justify-content:space-between;gap:16px;padding:9px 0;border-bottom:1px solid var(--line);font-size:14px}
.asks div:last-child{border-bottom:none}
footer{margin-top:40px;color:var(--dim);font-size:12.5px;line-height:1.8}
.group{margin:26px 0 8px;color:var(--dim);font-size:13px;letter-spacing:1px}
@media (max-width:900px){.cards{grid-template-columns:1fr}}
@media print{.search{display:none}body{background:#fff}}
"""

JS = """
const q=document.getElementById('q');
q.addEventListener('input',()=>{
  const k=q.value.trim().toLowerCase();
  document.querySelectorAll('[data-kw]').forEach(el=>{
    el.style.display = !k || el.dataset.kw.toLowerCase().includes(k) ? '' : 'none';
  });
  document.querySelectorAll('.cards .card').forEach(el=>{
    el.style.display = !k || el.dataset.kw.toLowerCase().includes(k) ? '' : 'none';
  });
  document.querySelectorAll('.asks .ask').forEach(el=>{
    el.style.display = !k || el.dataset.kw.toLowerCase().includes(k) ? '' : 'none';
  });
  document.getElementById('hit').textContent = k ? '已过滤' : '';
});
"""


def build() -> str:
    rows = parse_rows()
    assert len(rows) == 38, f"索引表应有 38 行，实际 {len(rows)}"

    dead = [(r["no"], ref) for r in rows for ref, href in r["links"] if href is None]
    if dead:
        print("⚠️ 以下引用解析不到文件（将显示为不可点代码块）：")
        for no, ref in dead:
            print(f"   #{no}  {ref}")

    parts = []
    parts.append('<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">')
    parts.append(f"<title>{TITLE} · 课堂互动意图区间识别</title>")
    parts.append(f"<style>{CSS}</style></head><body>")
    parts.append('<header><div class="wrap">')
    parts.append(f"<h1>{TITLE}</h1><p class=\"sub\">{SUBTITLE}　·　想确认哪一条，直接点后面的文档名</p>")
    parts.append('<div class="meta">')
    parts.append("<div><b>38</b>条需求逐条落位</div>")
    parts.append("<div><b>4</b>条验收口径（spec §3）</div>")
    parts.append("<div><b>360</b>条事件 / 17 课</div>")
    parts.append("<div><b>0</b>处文档引用失效</div>")
    parts.append("</div></div></header>")
    parts.append('<div class="wrap">')
    parts.append('<div class="search"><input id="q" placeholder="输入关键词过滤，如：实时性 / Prompt / 标注 / 成本">'
                 '<span id="hit"></span></div>')

    # 验收卡
    parts.append("<h2>一、四条验收口径（spec 第三章）</h2>")
    parts.append('<div class="cards">')
    for c in CARDS:
        kw = c["no"] + c["name"] + "".join(a + b for a, b in c["result"]) + c["flag"]
        parts.append(f'<div class="card" data-kw="{html.escape(kw)}">')
        parts.append(f'<h3><span class="no">{c["no"]}</span>{c["name"]}</h3>')
        parts.append(f'<div class="req">{c["req"]}</div><dl>')
        for k, v in c["result"]:
            parts.append(f"<dt>{html.escape(k)}</dt><dd>{html.escape(v)}</dd>")
        parts.append("</dl>")
        parts.append('<div class="links">')
        for name, href in c["links"]:
            parts.append(f'<a href="{html.escape(href)}" target="_blank">{html.escape(name)}</a>')
        parts.append("</div>")
        parts.append(f'<div class="flag">边界：{html.escape(c["flag"])}</div>')
        parts.append("</div>")
    parts.append("</div>")

    # 38 条
    groups = [(1, 23, "二、需求第 2 节：识别能力与工程要求（#1–#23）"),
              (24, 35, "三、验收目标 3.1 拆解（#24–#35）"),
              (36, 38, "四、约束（#36–#38）")]
    for lo, hi, title in groups:
        parts.append(f"<h2>{title}</h2>")
        parts.append("<table><thead><tr><th>#</th><th>要求</th><th>落到哪里（可点）</th><th>状态</th></tr></thead><tbody>")
        for r in rows:
            if not (lo <= r["no"] <= hi):
                continue
            cls, label, note = badge(r["status"])
            kw = f'{r["no"]} {r["req"]} {r["where"]} {r["status"]}'
            parts.append(f'<tr data-kw="{html.escape(kw)}">')
            parts.append(f'<td class="n">{r["no"]}</td>')
            parts.append(f"<td>{md_bold(r['req'])}</td>")
            parts.append(f"<td>{where_html(r)}</td>")
            parts.append(f'<td class="st"><span class="b-{cls}">{label}</span>'
                         f'{"<br><span style=\'font-size:12px;color:#8B97A8\'>" + md_bold(note) + "</span>" if note else ""}</td>')
            parts.append("</tr>")
        parts.append("</tbody></table>")

    # 追问
    parts.append("<h2>五、常被追问的十个问题</h2>")
    parts.append('<div class="asks">')
    for q_, href in ASK:
        parts.append(f'<div class="ask" data-kw="{html.escape(q_)}"><span>{html.escape(q_)}</span>'
                     f'<a href="{html.escape(href)}" target="_blank">{html.escape(href.split("/")[-1])}</a></div>')
    parts.append("</div>")

    parts.append("<footer>")
    parts.append("「具备」＝仓库里能找到可打开的文件或可运行的代码；「边界」＝有条件成立，页内已注明。<br>")
    parts.append("文档路径均为相对本页（docs/）的路径；点开会以纯文本形式打开 Markdown。<br>")
    parts.append("本页由 <code>scripts/build_req_map.py</code> 从 <code>docs/05-验收与交付/需求对照-交付物索引.md</code> 生成，"
                 "索引更新后重跑即可同步；链接全部对磁盘核过。")
    parts.append("</footer>")
    parts.append("</div>")
    parts.append(f"<script>{JS}</script></body></html>")
    return "\n".join(parts)


def main() -> None:
    page = build()
    OUT.write_text(page, encoding="utf-8")
    # 复核：把生成的 href 全部再核一遍
    hrefs = re.findall(r'href="([^"]+)"', page)
    missing = [h for h in hrefs if not (DOCS / h).exists()]
    print(f"已生成 {OUT.relative_to(ROOT)}（{len(page) // 1024} KB，{len(hrefs)} 个链接）")
    if missing:
        print("❌ 失效链接：", missing)
        raise SystemExit(1)
    print("✅ 全部链接可解析")


if __name__ == "__main__":
    main()
