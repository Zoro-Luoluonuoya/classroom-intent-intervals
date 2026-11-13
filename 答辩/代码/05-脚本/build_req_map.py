#!/usr/bin/env python3
"""生成《需求导航图》：单文件内嵌全部文档，点了就跳，不依赖文件能否被浏览器打开。

为什么是单文件：
    上一版链接到 .md，浏览器要么下载、要么 404（预览服务只映射一个 HTML）。
    现在把被引用到的文档全部渲染进同一页，导航项是页内锚点——
    任何浏览器、拷到任何机器都能点，导师只需要一个 HTML 文件。

数据源：
    docs/05-验收与交付/需求对照-交付物索引.md（38 行）＋ 文档间交叉引用（递归收全）

用法：
    python3 scripts/build_req_map.py

产物：docs/需求导航图.html
"""

from __future__ import annotations

import base64
import hashlib
import html
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from scripts.md_html import md_to_html  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
DOCS = ROOT / "docs"
SRC = DOCS / "05-验收与交付" / "需求对照-交付物索引.md"
OUT = DOCS / "需求导航图.html"

PACK_ONLY = False   # True = 只收当前 DOCS 目录内的文档（生成答辩包版本时打开）

TITLE = "需求导航图"
SUBTITLE = "38 条需求 ＋ 4 条交付要求 ＋ 4 条验收口径 → 落到哪份文档，点了就看"

CAT_ORDER = ["00-需求", "01-方案", "02-决策与约定", "03-实验记录", "04-标注与复核",
             "05-验收与交付", "06-审计", "90-归档"]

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
        "links": ["05-验收与交付/汇总报告.md", "05-验收与交付/典型案例.md",
                  "03-实验记录/S13-008无偏验证结果.md", "01-方案/spec.md"],
        "flag": "达标范围仅 017；008 未通过",
    },
    {
        "no": "3.2",
        "name": "标注样本：先冻结，再评估",
        "req": "标注集首次评估前冻结，保存标注人/日期/口径版本；每类建议 ≥10 正例，达不到按实际报告，不伪造。",
        "result": [
            ("017 全课", "32 个唯一事件 / 34 个标注窗口"),
            ("未指定 19 / 站立 15 个窗口", "均 ≥10"),
            ("举手 13 条候选复核", "TP 8 / FP 5，无全量真值，按实际报告"),
            ("008 盲审", "600–1200 s 冻结 3 条后才看系统输出"),
        ],
        "links": ["05-验收与交付/汇总报告.md", "04-标注与复核/标注口径-017-人工判定.md",
                  "03-实验记录/S12-008无偏验证预注册.md"],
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
        "links": ["03-实验记录/S4-延迟统计.md", "05-验收与交付/汇总报告.md", "01-方案/spec.md"],
        "flag": "ASR 是上界，需说明测量边界",
    },
    {
        "no": "3.4",
        "name": "完整运行：17 课从原始音频跑通",
        "req": "每课从原始音频开始，生成 manifest；失败与缺失必须列出；尾部不静默丢弃。",
        "result": [
            ("17 课", "全部 completed，0 失败、0 数据缺失、尾部 0 ms"),
            ("事件", "001–016 批处理 328 条 ＋ 017 整课 32 条 ＝ 360 条"),
            ("音频", "676.5 分钟（11 h 16 m）"),
            ("成本", "0.656 元 / 17 课，折 0.0291 元每 30 分钟"),
        ],
        "links": ["05-验收与交付/逐课分析结果-16课.md", "05-验收与交付/17课问答总览.md",
                  "05-验收与交付/需求对照-交付物索引.md", "01-方案/spec.md"],
        "flag": "17 课含 004/010/013 三门英语课，质量不计入中文分母",
    },
]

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
MD_LINK = re.compile(r"\[([^\]]+)\]\(([^)\s]+)\)")


def slug(rel: str) -> str:
    s = rel[:-3] if rel.endswith(".md") else rel
    s = s.replace("/", "－").replace(" ", "")
    return "d-" + s


# 答辩包的目录编号与 docs/ 不同（包内按 01/02/03 顺排），生成包版时把类别映射过去
PACK_RENUM = {"03-实验记录": "02-实验记录", "05-验收与交付": "03-验收与交付"}


def pack_rel(r: str) -> str:
    if not PACK_ONLY or "/" not in r:
        return r
    head, rest = r.split("/", 1)
    return f"{PACK_RENUM.get(head, head)}/{rest}"


IMG_MIME = {".svg": "image/svg+xml", ".png": "image/png", ".jpg": "image/jpeg",
            ".jpeg": "image/jpeg", ".gif": "image/gif", ".webp": "image/webp"}


def inline_image(src: str, rel_doc: str) -> str | None:
    """本地图片 → data URI（单文件导航图也能显示）；外部链接原样返回 None。"""
    if src.startswith(("http://", "https://", "data:")):
        return None
    cand = (DOCS / rel_doc).parent / src.split("?")[0]
    cand = cand.resolve()
    try:
        cand.relative_to(DOCS.resolve())
    except ValueError:
        return None
    mime = IMG_MIME.get(cand.suffix.lower())
    if not cand.is_file() or not mime:
        return None
    b64 = base64.b64encode(cand.read_bytes()).decode("ascii")
    return f"data:{mime};base64,{b64}"


def resolve(ref: str) -> str | None:
    """引用 → 相对 docs/ 的路径；解析不到、或指向代码/数据时返回 None。"""
    r = pack_rel(ref.strip().rstrip("。，,;；"))
    r = LINE_NO.sub("", r)
    if not r or len(r) > 200 or "\n" in r or "*" in r or r.startswith(("http", "#")):
        return None
    if r.startswith("docs/"):
        cand = pack_rel(r[len("docs/"):])      # 包内版：docs/05-x → 03-x
        if (DOCS / cand).exists():
            return cand
    r = pack_rel(r)
    if (DOCS / r).exists():
        return r
    if "/" not in r:
        hits = [p for p in DOCS.rglob(r) if p.is_file()]
        if len(hits) == 1:
            return str(hits[0].relative_to(DOCS))
    return None


def parse_rows():
    text = SRC.read_text(encoding="utf-8")
    rows = []
    for line in text.splitlines():
        if not line.startswith("|"):
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) != 4 or not cells[0].isdigit():
            continue
        rows.append({"no": int(cells[0]), "req": cells[1], "where": cells[2], "status": cells[3]})
    return rows


def md_bold(text: str) -> str:
    return re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", html.escape(text))


def badge(status: str):
    if status.startswith("✅"):
        return "ok", "具备", status.lstrip("✅").strip()
    if status.startswith("⚠️"):
        return "warn", "边界", status.lstrip("⚠️").strip()
    if "不做" in status:
        return "skip", "不做", status.replace("🚫", "").strip()
    return "ok", "具备", status


def collect_docs(rows) -> dict[str, str]:
    """递归收集被引用到的 md，返回 {相对 docs 的路径: 原文}。"""
    pending: list[str] = []
    for r in rows:
        for ref in REF.findall(r["where"]):
            p = resolve(ref)
            if p:
                pending.append(p)
    for c in CARDS:
        pending.extend(c["links"])
    pending.extend(p for _, p in ASK)

    found: dict[str, str] = {}
    while pending:
        rel = pack_rel(pending.pop())          # 卡片/十问里写的是 docs 编号，包版要换
        if rel in found or not rel.endswith(".md"):
            continue
        path = DOCS / rel
        if not path.exists():
            continue
        text = path.read_text(encoding="utf-8", errors="ignore")
        found[rel] = text
        urls = [u.split("#")[0] for _, u in MD_LINK.findall(text)]
        urls += [r for r in REF.findall(text) if "\n" not in r and len(r) < 200]  # 反引号里的路径
        for url in urls:
            if not url or url.startswith(("http", "#")):
                continue
            rel2 = resolve(url)
            if rel2:
                pending.append(rel2)
                continue
            cand = (path.parent / url).resolve()
            try:
                sub = cand.relative_to(DOCS)
            except ValueError:
                continue
            if cand.exists() and cand.suffix == ".md":
                pending.append(str(sub))
    return found


CSS = """
:root{--blue:#1E4FA8;--blue-l:#E8EFF8;--ink:#1A2230;--mid:#4A5568;--dim:#8B97A8;--line:#E5E7EB;--red:#D9534F;--amber:#B8860B}
*{box-sizing:border-box}
body{margin:0;background:#F7F9FC;color:var(--ink);font:15px/1.65 -apple-system,"PingFang SC","Microsoft YaHei",sans-serif}
.wrap{max-width:1180px;margin:0 auto;padding:0 24px 80px}
header{background:#fff;border-bottom:1px solid var(--line);padding:26px 0 18px;margin-bottom:20px}
h1{margin:0 0 6px;font-size:27px}
.sub{color:var(--mid);margin:0}
.meta{display:flex;gap:26px;margin-top:14px;flex-wrap:wrap}
.meta div{font-size:13px;color:var(--dim)}
.meta b{display:block;font-size:20px;color:var(--blue);font-family:Arial}
.search{position:sticky;top:0;z-index:9;background:#F7F9FC;padding:10px 0;display:flex;gap:12px;align-items:center;border-bottom:1px solid var(--line)}
.search input{flex:1;padding:10px 14px;border:1px solid var(--line);border-radius:8px;font-size:15px;background:#fff}
.search span{font-size:13px;color:var(--dim);white-space:nowrap}
h2.sec{font-size:20px;margin:32px 0 14px;padding-left:12px;border-left:4px solid var(--blue)}
.cards{display:grid;grid-template-columns:1fr 1fr;gap:16px}
.card{background:#fff;border:1px solid var(--line);border-radius:10px;padding:18px 20px}
.card h3{margin:0 0 4px;font-size:17px}
.card .no{display:inline-block;background:var(--blue);color:#fff;font:bold 13px Arial;border-radius:4px;padding:1px 7px;margin-right:8px;vertical-align:2px}
.card .req{color:var(--mid);font-size:13.5px;margin:8px 0 12px}
.card dl{margin:0;display:grid;grid-template-columns:auto 1fr;gap:4px 12px;font-size:13.5px}
.card dt{color:var(--dim);white-space:nowrap}
.card dd{margin:0}
.card .links{margin-top:12px;padding-top:10px;border-top:1px dashed var(--line);display:flex;flex-wrap:wrap;gap:6px 14px;font-size:13.5px}
.card .flag{margin-top:10px;font-size:12.5px;color:var(--red)}
table{width:100%;border-collapse:collapse;background:#fff;border:1px solid var(--line);font-size:14px}
th{background:var(--blue-l);color:var(--blue);text-align:left;font-size:13px;padding:10px 12px;border-bottom:1px solid var(--line)}
td{padding:10px 12px;border-bottom:1px solid var(--line);vertical-align:top}
td.n{color:var(--dim);font-family:Arial;width:38px}
td.st{width:100px}
a{color:var(--blue);text-decoration:none;border-bottom:1px solid rgba(30,79,168,.25)}
a:hover{background:var(--blue-l)}
code{font-family:"SF Mono",Menlo,monospace;font-size:12.5px;background:#F2F4F8;padding:1px 5px;border-radius:4px;color:var(--mid)}
.b-ok{color:#1F7A46}.b-warn{color:var(--amber)}.b-skip{color:var(--dim)}
.asks{background:#fff;border:1px solid var(--line);padding:6px 20px}
.asks div{display:flex;justify-content:space-between;gap:16px;padding:9px 0;border-bottom:1px solid var(--line);font-size:14px}
.asks div:last-child{border-bottom:none}
article{background:#fff;border:1px solid var(--line);border-radius:10px;padding:26px 34px;margin:18px 0;scroll-margin-top:60px}
article:target{border-color:var(--blue);box-shadow:0 0 0 3px rgba(30,79,168,.08)}
.doc-head{display:flex;justify-content:space-between;align-items:baseline;gap:16px;border-bottom:1px solid var(--line);padding-bottom:10px;margin-bottom:16px}
.doc-head .path{font:12.5px "SF Mono",Menlo,monospace;color:var(--dim)}
.doc-head a{font-size:13px;white-space:nowrap}
article h2{margin:22px 0 10px;font-size:21px}
article h3{margin:20px 0 8px;font-size:17px;color:#14356F}
article h4{margin:16px 0 6px;font-size:15.5px;color:var(--mid)}
article p{margin:10px 0}
article ul,article ol{margin:10px 0;padding-left:24px}
article li{margin:3px 0}
article li.sub{margin-left:18px;list-style:circle}
article blockquote{margin:12px 0;padding:8px 14px;background:var(--blue-l);border-left:3px solid var(--blue);color:var(--mid);font-size:14px}
article blockquote p{margin:4px 0}
article hr{border:none;border-top:1px solid var(--line);margin:22px 0}
.tw{overflow-x:auto;margin:12px 0}
article table{font-size:13.5px}
article th,article td{padding:7px 10px}
pre.code{background:#0F1B2D;color:#DCE6F2;padding:12px 14px;border-radius:8px;overflow-x:auto;font-size:12.5px;line-height:1.55}
pre.code code{background:none;color:inherit;padding:0}
.section-hint{color:var(--dim);font-size:13px;margin:26px 0 0}
.tip{background:#fff;border:1px dashed var(--line);border-radius:8px;padding:10px 14px;margin:0 0 18px;font-size:13.5px;color:var(--mid)}
.tip b{color:var(--blue)}
.doc-head .open-new{font-size:13px;color:var(--blue);margin-right:14px}
#toast{position:fixed;left:50%;bottom:28px;transform:translateX(-50%);background:#1A2230;color:#fff;padding:10px 16px;border-radius:8px;font-size:13.5px;opacity:0;transition:opacity .2s;z-index:99;pointer-events:none}
/* 单篇阅读窗口：去掉卡片边框，正文居中，窄边距 */
body.solo{background:#fff}
body.solo .wrap{max-width:900px;padding:28px 34px 80px}
body.solo article{border:none;border-radius:0;margin:0;padding:0}
body.solo .doc-head a{display:none}
body.solo .doc-head{position:sticky;top:0;background:#fff;padding-top:6px}
footer{margin-top:34px;color:var(--dim);font-size:12.5px;line-height:1.9}
@media (max-width:900px){.cards{grid-template-columns:1fr}article{padding:18px}}
@media print{.search{display:none}}
"""

JS = r"""
const DOC_CSS = __DOC_CSS__;

/* 把某篇文章拼成一个可独立打开的完整 HTML（用于新窗口阅读） */
function docHTML(id){
  const art=document.getElementById(id);
  if(!art) return null;
  const h=art.querySelector('h2');
  const title=(h?h.textContent:id).slice(0,60);
  const inner=art.innerHTML;
  return '<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">'
    + '<title>'+title+'</title><style>'+DOC_CSS+'</style></head>'
    + '<body class="solo"><div class="wrap">'+inner+'</div>'
    + '<script>document.addEventListener("click",function(e){'
    + 'var a=e.target.closest(\'a[href^="#d-"]\');if(!a)return;'
    + 'if(e.metaKey||e.ctrlKey||e.shiftKey||e.altKey)return;'
    + 'var id=a.getAttribute("href").slice(1);'
    + 'var html=window.opener&&window.opener.docHTML?window.opener.docHTML(id):null;'
    + 'if(!html)return;e.preventDefault();'
    + 'document.open();document.write(html);document.close();window.scrollTo(0,0);'
    + '});<\/script></body></html>';
}

function toast(msg){
  let t=document.getElementById('toast');
  if(!t){t=document.createElement('div');t.id='toast';document.body.appendChild(t);}
  t.textContent=msg; t.style.opacity='1';
  clearTimeout(window.__t); window.__t=setTimeout(()=>{t.style.opacity='0';},2600);
}

/* 打开某篇：优先独立窗口；被拦截就开新标签页定位；都不行才让浏览器走页内锚点 */
function openDoc(id){
  const html=docHTML(id);
  if(!html) return false;
  let w=null;
  try{ w=window.open('','_blank'); }catch(e){ w=null; }
  if(w){
    try{
      w.document.open(); w.document.write(html); w.document.close();
      return true;
    }catch(e){ try{ w.close(); }catch(_){} }
  }
  try{
    const a=document.createElement('a');
    a.href=location.href.split('#')[0]+'#'+id;
    a.target='_blank'; a.rel='noopener';
    document.body.appendChild(a); a.click(); a.remove();
    toast('已在新标签页打开（浏览器拦截了独立窗口）');
    return true;
  }catch(e){ return false; }
}

document.addEventListener('click',function(e){
  const a=e.target.closest('a[href^="#d-"]');
  if(!a) return;
  if(e.metaKey||e.ctrlKey||e.shiftKey||e.altKey) return;   // 用户想自己开标签页
  if(openDoc(a.getAttribute('href').slice(1))) e.preventDefault();
});

const q=document.getElementById('q');
q.addEventListener('input',()=>{
  const k=q.value.trim().toLowerCase();
  let hit=0;
  document.querySelectorAll('[data-kw]').forEach(el=>{
    const on = !k || el.dataset.kw.toLowerCase().includes(k);
    el.style.display = on?'':'none';
    if(on) hit++;
  });
  document.getElementById('hit').textContent = k ? ('命中 '+hit+' 条') : '';
});
"""


def build() -> str:
    rows = parse_rows()
    assert len(rows) == 42, f"索引表应有 42 行（38 需求 + 4 交付要求），实际 {len(rows)}"
    docs = collect_docs(rows)

    def anchor(rel: str) -> str | None:
        return "#" + slug(rel) if rel in docs else None

    def link(rel: str) -> str:
        a = anchor(rel)
        if a:
            return f'<a href="{a}">{html.escape(rel)}</a>'
        return f"<code>{html.escape(rel)}</code>"

    page = ['<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">',
            f"<title>{TITLE} · 课堂互动意图区间识别</title>",
            f"<style>{CSS}</style></head><body id='top'>",
            '<header><div class="wrap">',
            f'<h1>{TITLE}</h1><p class="sub">{SUBTITLE}</p>',
            ('<p class="sub" style="margin-top:6px;font-size:13.5px">配套 PPT：答辩-课堂互动意图区间识别.pptx（28 页）。'
             '本页只收答辩包内的文档，标灰的路径属于完整仓库、未随包发放。</p>' if PACK_ONLY else ''),
            '<div class="meta">',
            "<div><b>42</b>条要求逐条落位</div>",
            "<div><b>4</b>条验收口径（spec §3）</div>",
            f"<div><b>{len(docs)}</b>份文档已内嵌本页</div>",
            "<div><b>360</b>条事件 / 17 课</div>",
            "</div></div></header>",
            '<div class="wrap">',
            '<div class="search"><input id="q" placeholder="输入关键词过滤，如：实时性 / Prompt / 标注 / 成本">'
            '<span id="hit"></span></div>',
            '<p class="tip">点任意<b>文档名</b> → 在新窗口单篇阅读（Esc 或 ⌘W 关闭）；'
            '阅读窗口里的文档路径也可点，会在同一窗口里继续跳转；'
            '按住 <b>⌘</b> 点击则用浏览器新标签页打开整页导航图。</p>']

    page.append('<h2 class="sec">一、四条验收口径（spec 第三章）</h2><div class="cards">')
    for c in CARDS:
        kw = c["no"] + c["name"] + "".join(a + b for a, b in c["result"]) + c["flag"]
        page.append(f'<div class="card" data-kw="{html.escape(kw)}">')
        page.append(f'<h3><span class="no">{c["no"]}</span>{c["name"]}</h3>')
        page.append(f'<div class="req">{c["req"]}</div><dl>')
        for k, v in c["result"]:
            page.append(f"<dt>{html.escape(k)}</dt><dd>{html.escape(v)}</dd>")
        page.append('</dl><div class="links">')
        for rel in c["links"]:
            if PACK_ONLY and anchor(rel) is None:
                continue
            page.append(link(rel))
        page.append("</div>")
        page.append(f'<div class="flag">边界：{html.escape(c["flag"])}</div></div>')
    page.append("</div>")

    groups = [(1, 23, "二、需求第 2 节：识别能力与工程要求（#1–#23）"),
              (24, 35, "三、验收目标 3.1 拆解（#24–#35）"),
              (36, 38, "四、约束（#36–#38）"),
              (39, 42, "五、交付要求：怎么交（#39–#42）")]
    for lo, hi, title in groups:
        page.append(f'<h2 class="sec">{title}</h2>')
        page.append("<table><thead><tr><th>#</th><th>要求</th><th>落到哪里（可点）</th><th>状态</th></tr></thead><tbody>")
        for r in rows:
            if not (lo <= r["no"] <= hi):
                continue
            cls, label, note = badge(r["status"])
            page.append(f'<tr data-kw="{html.escape(str(r["no"]) + r["req"] + r["where"])}">')
            page.append(f'<td class="n">{r["no"]}</td><td>{md_bold(r["req"])}</td><td>')
            for chunk in re.split(r"(`[^`]+`)", r["where"]):
                if chunk.startswith("`") and chunk.endswith("`") and len(chunk) > 2:
                    ref = chunk[1:-1]
                    rel = resolve(ref)
                    page.append(link(rel) if rel else f"<code>{html.escape(ref)}</code>")
                else:
                    page.append(md_bold(chunk))
            page.append("</td>")
            note_html = f'<br><span style="font-size:12px;color:#8B97A8">{md_bold(note)}</span>' if note else ""
            page.append(f'<td class="st"><span class="b-{cls}">{label}</span>{note_html}</td></tr>')
        page.append("</tbody></table>")

    page.append('<h2 class="sec">六、常被追问的十个问题</h2><div class="asks">')
    for q_, rel in ASK:
        if PACK_ONLY and anchor(rel) is None:
            continue
        page.append(f'<div data-kw="{html.escape(q_)}"><span>{html.escape(q_)}</span>{link(rel)}</div>')
    page.append("</div>")

    page.append('<h2 class="sec" id="docs">七、文档全文（点条目在新窗口阅读；不打开新窗口时也可在此顺序读）</h2>')
    page.append('<p class="section-hint">按九类目录排序；每节标题下方是仓库里的真实路径，'
                '便于在编辑器里打开同一份文件。</p>')

    def sort_key(rel: str):
        cat = rel.split("/")[0] if "/" in rel else ""
        return (CAT_ORDER.index(cat) if cat in CAT_ORDER else 99, rel)

    for rel in sorted(docs, key=sort_key):
        def res(url, _self=rel):
            url = url.split("#")[0]
            if not url or url.startswith(("http", "#")):
                return "#" + slug(_self)
            cand = (DOCS / _self).parent / url
            try:
                sub = str(cand.resolve().relative_to(DOCS))
            except ValueError:
                return None
            return anchor(sub)

        page.append(f'<article id="{slug(rel)}">')
        page.append('<div class="doc-head">'
                    f'<span class="path">docs/{html.escape(rel)}</span>'
                    f'<a href="#top">↑ 回到导航</a></div>')
        def code_res(ref, _self=rel):
            rel2 = resolve(ref)
            return anchor(rel2) if rel2 else None

        def img_res(src, _self=rel):
            return inline_image(src, _self)

        page.append(md_to_html(docs[rel], resolver=res, code_resolver=code_res, img_resolver=img_res))
        page.append("</article>")

    manifest = {rel: hashlib.sha1(text.encode("utf-8")).hexdigest()[:12] for rel, text in docs.items()}
    payload = json.dumps(manifest, ensure_ascii=False).replace("</", "<\\/")
    page.append(f'<script type="application/json" id="doc-manifest">{payload}</script>')

    page.append("<footer>")
    page.append("「具备」＝仓库里能找到可打开的文件或可运行的代码；「边界」＝有条件成立，页内已注明。<br>")
    page.append("本页由 <code>scripts/build_req_map.py</code> 生成：需求表取自 "
                "<code>docs/05-验收与交付/需求对照-交付物索引.md</code>，正文取自 docs/ 下的原始 Markdown，"
                f"共内嵌 {len(docs)} 份。索引或正文更新后重跑即可同步。<br>")
    page.append("单文件、无外部依赖：拷给任何人，双击就能看，链接不会失效。")
    page.append("</footer></div>")
    page.append("<script>" + JS.replace("__DOC_CSS__", json.dumps(CSS, ensure_ascii=False).replace("</", "<\\/")) + "</script></body></html>")
    return "\n".join(page)


def main() -> None:
    text = build()
    OUT.write_text(text, encoding="utf-8")
    size = len(text.encode("utf-8"))
    anchors = set(re.findall(r'id="(d-[^"]+)"', text))
    hrefs = re.findall(r'href="(#d-[^"]+)"', text)
    dead = sorted({h[1:] for h in hrefs} - anchors)
    print(f"已生成 {OUT.relative_to(ROOT)}（{size/1024:.0f} KB，{len(anchors)} 份文档，{len(hrefs)} 个页内链接）")
    if dead:
        print("❌ 指向不存在的锚点：", dead[:5])
        raise SystemExit(1)
    print("✅ 所有页内链接都能落地")


if __name__ == "__main__":
    main()
