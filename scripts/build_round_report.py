#!/usr/bin/env python3
"""生成《17 课全量轮 · 可视化报告》：这一轮是真实调用模型规模最大的一次。

对应交付要求：「每轮实际调用模型的测试生成一份可视化报告，写清测试场景、Prompt、
本轮改动、结果、失败案例、耗时和费用；具体输入、原始输出和程序处理结果折叠展示。」

数据来源（全部已落盘，不重跑）：
    data/labels/doubao_cost_17courses.json          每课调用/ token / 费用
    data/replay/doubao_lite_20261111/<seq>/summary.json   门控、候选、FSM 事件数、墙钟
    data/replay/doubao_lite_20261111/<seq>/replay.jsonl   逐片段：输入文本、规则判定、模型判定、耗时
    data/replay/017_full_doubao_lite_cold2_20261111/      017 整课同结构
    data/replay/doubao_lite_20261111/<seq>/nlp_cache.sqlite3  原始输出（payload_json 含 reason）

产物：docs/reports/17courses-doubao.html
用法：python3 scripts/build_round_report.py
"""

from __future__ import annotations

import html
import json
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "docs" / "reports" / "17courses-doubao.html"
COST = ROOT / "data" / "labels" / "doubao_cost_17courses.json"
BASE16 = ROOT / "data" / "replay" / "doubao_lite_20261111"
BASE017 = ROOT / "data" / "replay" / "017_full_doubao_lite_cold2_20261111"

TITLE = "17 课全量轮 · 模型调用与结果"
SUBTITLE = "doubao-seed-2-0-lite-260428 · 门控 v3 · 冷启动缓存"

INTENT_CN = {
    "invite_answer_unspecified": "未指定动作",
    "invite_stand_answer": "要求起立",
    "invite_hand_raise": "要求举手",
    "none": "非目标",
}


def course_dir(seq: str) -> Path:
    return BASE017 if seq == "017" else BASE16 / seq


def load_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def load_replay(path: Path) -> list[dict]:
    if not path.exists():
        return []
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            rows.append(json.loads(line))
    return rows


def prompt_block(md_path: Path, heading: str) -> str:
    """从《最终Prompt.md》里抽出某个小节下的第一个 ``` 代码块。"""
    if not md_path.exists():
        return ""
    lines = md_path.read_text(encoding="utf-8").splitlines()
    try:
        i = next(k for k, l in enumerate(lines) if l.startswith(heading))
    except StopIteration:
        return ""
    out, inside = [], False
    for line in lines[i + 1:]:
        if line.strip().startswith("```"):
            if inside:
                break
            inside = True
            continue
        if inside:
            out.append(line)
    return "\n".join(out)


def load_cache_sample(path: Path, limit: int = 12) -> list[dict]:
    if not path.exists():
        return []
    con = sqlite3.connect(path)
    try:
        cur = con.execute(
            "select model, payload_json, input_tokens, output_tokens, created_at "
            "from nlp_cache order by created_at limit ?",
            (limit,),
        )
        return [
            {"model": r[0], "payload": r[1], "in": r[2], "out": r[3], "at": r[4]}
            for r in cur.fetchall()
        ]
    finally:
        con.close()


CSS = """
:root{--blue:#1E4FA8;--blue-l:#E8EFF8;--ink:#1A2230;--mid:#4A5568;--dim:#8B97A8;--line:#E5E7EB;--red:#D9534F}
*{box-sizing:border-box}
body{margin:0;background:#F7F9FC;color:var(--ink);font:15px/1.65 -apple-system,"PingFang SC","Microsoft YaHei",sans-serif}
.wrap{max-width:1180px;margin:0 auto;padding:0 24px 70px}
header{background:#fff;border-bottom:1px solid var(--line);padding:26px 0 18px;margin-bottom:22px}
h1{margin:0 0 6px;font-size:26px}
.sub{color:var(--mid);margin:0}
h2{font-size:20px;margin:32px 0 12px;padding-left:12px;border-left:4px solid var(--blue)}
h3{font-size:16px;margin:20px 0 8px;color:#14356F}
table{width:100%;border-collapse:collapse;background:#fff;border:1px solid var(--line);font-size:13.5px}
th{background:var(--blue-l);color:var(--blue);text-align:left;padding:8px 10px;border-bottom:1px solid var(--line);font-size:13px}
td{padding:7px 10px;border-bottom:1px solid var(--line);vertical-align:top}
tr:last-child td{border-bottom:none}
td.n{font-family:Arial;color:var(--dim)}
a{color:var(--blue);text-decoration:none;border-bottom:1px solid rgba(30,79,168,.28)}
a:hover{background:var(--blue-l)}
td a{white-space:nowrap}
code{font-family:"SF Mono",Menlo,monospace;font-size:12.5px;background:#F2F4F8;padding:1px 5px;border-radius:4px;color:var(--mid)}
.kpi{display:flex;gap:14px;flex-wrap:wrap;margin:14px 0}
.kpi div{background:#fff;border:1px solid var(--line);border-radius:8px;padding:12px 16px;min-width:170px}
.kpi b{display:block;font:bold 24px Arial;color:var(--blue)}
.kpi span{font-size:12.5px;color:var(--dim)}
details{background:#fff;border:1px solid var(--line);border-radius:8px;margin:10px 0;padding:10px 14px}
summary{cursor:pointer;font-size:14px;font-weight:bold;color:var(--blue)}
details table{margin-top:10px}
.txt{color:var(--mid);font-size:12.5px}
.warn{color:var(--red)}
pre.code{background:#0F1B2D;color:#DCE6F2;padding:12px 14px;border-radius:8px;overflow-x:auto;font-size:12.5px;line-height:1.55;white-space:pre-wrap}
footer{margin-top:34px;color:var(--dim);font-size:12.5px;line-height:1.9}
"""


def build() -> str:
    cost = load_json(COST)
    courses = cost["courses"]
    total = cost["total"]

    page = ['<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">',
            f"<title>{TITLE}</title><style>{CSS}</style></head><body>",
            '<header><div class="wrap">',
            f"<h1>{TITLE}</h1><p class=\"sub\">{SUBTITLE}</p>",
            '<p class="sub" style="margin-top:8px;font-size:13.5px">'
            '这一轮与前三份报告的区别：v12 / v14 是<b>规则重放</b>（0 次模型调用），'
            '本报告是<b>实际调用模型</b>的轮次——1,296 次调用、冷启动缓存、逐课计费。</p>',
            "</div></header><div class=\"wrap\">"]

    # 1 场景
    page.append("<h2>1. 测试场景</h2>")
    page.append("<table><tbody>"
                "<tr><th style='width:180px'>课程范围</th><td>001–016 批量 + 017 整课，共 17 节 / 676.5 分钟</td></tr>"
                "<tr><th>输入</th><td>各课 ASR 稳定片段（16 课取批处理产物，017 取整课产物）；不做 1 倍速限制，属片段级重放</td></tr>"
                "<tr><th>模型</th><td><code>doubao-seed-2-0-lite-260428</code>，<code>reasoning_effort=none</code>，OpenAI 兼容网关</td></tr>"
                "<tr><th>评估口径</th><td>事件级 IoU ≥ 0.5，按「课程 + 意图」窗口一对一匹配；仅 017 有冻结真值，其余 16 课无人工真值，只报事件数与费用</td></tr>"
                "<tr><th>缓存</th><td>全部冷启动（不使用历史判定），因此费用代表「第一次跑这节课」的成本</td></tr>"
                "</tbody></table>")

    # 2 Prompt（带文件指针：点版本名直接跳到答辩包里的原文）
    NAV = "../需求导航图.html"
    ANCHOR_PROMPT = NAV + "#d-05-验收与交付－最终Prompt"
    ANCHOR_SUMMARY = NAV + "#d-05-验收与交付－汇总报告"
    ANCHOR_S4 = NAV + "#d-03-实验记录－S4-门控对比-017"

    page.append("<h2>2. Prompt 版本</h2>")
    page.append('<p class="sub" style="font-size:13px;margin:0 0 10px">'
                "点版本名可直接打开原文（在《需求导航图》里定位到对应文档）；每一版「是什么」都写在下面这张表里。</p>")
    page.append("<table><thead><tr><th style='width:130px'>版本</th><th style='width:150px'>用在哪</th>"
                "<th>这一版是什么</th><th style='width:150px'>看原文</th></tr></thead><tbody>")
    page.append(
        "<tr><td><b>nlp-intent-v2</b></td><td>首判（首版）</td>"
        "<td>首版 Prompt：只做「是否邀请作答 + 三类」的粗判，配合 v1 门控（仅有规则判为候选才调模型）。"
        "代码中已不保留全文，改动痕迹见汇总报告 §1 首版/最终版对照与 S4 门控对比的版本 A。</td>"
        f"<td><a href='{ANCHOR_SUMMARY}'>汇总报告 §1</a></td></tr>"
    )
    page.append(
        "<tr><td><b>nlp-intent-v3</b><br><span class='txt'>当前生效</span></td><td>首判（主通道）</td>"
        "<td>现行默认版：逐句扫描 20 秒窗口，判定是否发起作答邀请并分类到三类之一；输出 "
        "<code>intent_types</code> / <code>confidence</code> / <code>reason</code> 结构化 JSON；"
        "含误判排除条款（教师反馈、确认性追问、齐读、仪式性提问等）。全文见下。</td>"
        f"<td><a href='{ANCHOR_PROMPT}'>最终 Prompt §2</a></td></tr>"
    )
    page.append(
        "<tr><td><b>refine-v2</b></td><td>二遍召回</td>"
        "<td>首判为空、且片段是终稿时追加一次判定，专门收「首判漏掉的邀请」；本轮共触发 417 次。"
        "缓存键前缀为 <code>refine-v2:&lt;model&gt;</code>，与首判分开计费与统计。</td>"
        f"<td><a href='{ANCHOR_PROMPT}'>最终 Prompt §3</a></td></tr>"
    )
    page.append(
        "<tr><td><b>nlp-intent-v4</b><br><span class='txt'>未采用</span></td><td>对比实验</td>"
        "<td>实验版：改写第 1、9 条并新增第 10–12 条，输出格式不变。三项对比均未超过 v3"
        "（0–600 s 88.9/88.9 vs 84.2/88.9；整课重放 78.1/73.5），因此默认仍是 v3。</td>"
        f"<td><a href='{ANCHOR_PROMPT}'>最终 Prompt §7</a></td></tr>"
    )
    page.append("</tbody></table>")
    page.append("<table style='margin-top:10px'><tbody>"
                "<tr><th style='width:180px'>上下文</th><td>最近 20 秒滑动窗口，最多 5 句（当前句 + 4 条历史）</td></tr>"
                "<tr><th>默认版本</th><td><code>DEFAULT_PROMPT_VERSION = \"nlp-intent-v3\"</code>；环境变量显式指定 v4 才切换</td></tr>"
                "</tbody></table>")

    v3_text = prompt_block(ROOT / "docs" / "05-验收与交付" / "最终Prompt.md", "## 2. 系统 Prompt")
    refine_text = prompt_block(ROOT / "docs" / "05-验收与交付" / "最终Prompt.md", "## 3. 二遍召回 Prompt")
    if v3_text:
        page.append("<details><summary>Prompt 正文：nlp-intent-v3（首判，逐字）</summary>"
                    f"<pre class='code'>{html.escape(v3_text)}</pre></details>")
    if refine_text:
        page.append("<details><summary>Prompt 正文：refine-v2（二遍召回，逐字）</summary>"
                    f"<pre class='code'>{html.escape(refine_text)}</pre></details>")

    # 3 改动
    page.append("<h2>3. 本轮改动</h2>")
    page.append("<table><tbody>"
                "<tr><th style='width:180px'>D-024 换模型</th><td>意图分析从平台 NLP 切到豆包网关，并开始按 token 计费；同一批片段可比</td></tr>"
                "<tr><th>规则侧改动</th><td>D-019 教师话语过滤与长片段边界、D-020 相邻问题拆分、D-022 课堂事务排除、D-023 任务说明与过渡边界</td></tr>"
                "<tr><th>口径提示</th><td>本轮逐课事件合计 <b>395</b> 条；v14 定稿重放为 <b>360</b> 条（001–016 共 328、017 为 32）。"
                "两次运行不可互比——二遍触发次数与规则收口都不同，本表数字只对本轮费用负责。</td></tr>"
                "<tr><th>缓存策略</th><td>按「模型 + Prompt 版本 + 窗口文本」写 SQLite；本轮全冷启动，用于测真实成本</td></tr>"
                "</tbody></table>")

    # 4 结果
    page.append("<h2>4. 结果（17 课逐课）</h2>")
    page.append("<table><thead><tr><th>课</th><th>分钟</th><th>片段</th><th>调用</th><th>其中二遍</th>"
                "<th>预测事件</th><th>密度</th><th>费用(元)</th><th>元/30 分钟</th><th>降级</th></tr></thead><tbody>")
    for c in courses:
        minutes = c["audio_ms"] / 60000
        dens = c["events"] / minutes if minutes else 0
        page.append(
            f'<tr><td class="n">{c["seq"]}</td><td>{minutes:.1f}</td><td>{c["segments"]}</td>'
            f'<td>{c["calls"]}</td><td>{c["refine_calls"]}</td><td>{c["events"]}</td>'
            f'<td>{dens:.2f}</td><td>{c["cost_cny"]:.6f}</td><td>{c["cny_per_30min"]:.4f}</td>'
            f'<td>{"<span class=warn>1</span>" if c["degraded"] else "0"}</td></tr>'
        )
    page.append(
        f'<tr><td class="n"><b>合计</b></td><td><b>{total["audio_ms"]/60000:.1f}</b></td>'
        f'<td><b>{total["segments"]}</b></td><td><b>{total["calls"]}</b></td>'
        f'<td><b>{total["refine_calls"]}</b></td><td><b>{sum(c["events"] for c in courses)}</b></td>'
        f'<td><b>—</b></td><td><b>{total["cost_cny"]:.6f}</b></td><td><b>0.0291</b></td><td><b>1</b></td></tr>'
    )
    page.append("</tbody></table>")
    page.append('<p class="sub" style="margin-top:10px;font-size:13px">'
                '017 是唯一有冻结真值的课：本轮的 31 条预测在 34 个标注窗口上为 '
                '<b>P 93.55% / R 85.29%</b>（TP 29 / FP 2 / FN 5）；另 16 课无人工真值，只能报事件数与费用，不能报 P/R。<br>'
'同一门 017 在 v14 定稿重放中是 32 条（P 96.88% / R 91.18%）——本轮二遍触发 31 次、重放 28 次，'
                '属两次运行差异，两个数不互比。</p>')

    # 5 失败案例
    page.append("<h2>5. 失败案例</h2>")
    page.append("<table><thead><tr><th>类型</th><th>表现</th><th>归因</th></tr></thead><tbody>"
                "<tr><td><b>英语课整类失效</b></td><td>010 预测 0 条、013 预测 1 条、004 预测 4 条（密度 0.00 / 0.02 / 0.11）</td>"
                "<td>中文门控与中文 Prompt 对英语课堂不适用；010 / 013 人工抽听各有 13 / 22 条作答邀请未被识别</td></tr>"
                "<tr><td><b>跨课切分粒度</b></td><td>008 冻结后盲审 TP 0 / FP 8 / FN 3，最高 IoU 0.26</td>"
                "<td>不是分类错——系统每段都判对了「在提问」，但把同一道题的连续追问拆成 6 段</td></tr>"
                "<tr><td><b>单次降级</b></td><td>007 出现 1 次 <code>degraded=1</code></td>"
                "<td>一次模型调用失败后回退规则结论；调用数与费用按已记录值统计</td></tr>"
                "</tbody></table>")

    # 6 耗时与费用
    page.append("<h2>6. 耗时与费用</h2>")
    page.append('<div class="kpi">'
                f'<div><b>{total["calls"]:,}</b><span>模型调用（含 417 次二遍）</span></div>'
                f'<div><b>{total["input_tokens"]:,}</b><span>输入 token</span></div>'
                f'<div><b>{total["output_tokens"]:,}</b><span>输出 token</span></div>'
                f'<div><b>{total["cost_cny"]:.3f} 元</b><span>17 课合计</span></div>'
                f'<div><b>0.0291 元</b><span>折每 30 分钟（达标线 0.04）</span></div>'
                "</div>")
    page.append('<p class="sub" style="font-size:13px">'
                '单课超线三节：017（0.0478）、008（0.0473）、012（0.0455）——不能只报平均数。'
                '本报告只含问答模型费用，ASR 按音频秒数另计。</p>')

    # 7 明细（折叠）
    page.append("<h2>7. 事件明细（折叠）</h2>")
    page.append('<p class="sub" style="font-size:13px">每课折叠内是<b>候选片段</b>级明细：'
                '输入文本、规则判定、模型判定（含置信度）、单次耗时。'
                '模型原始响应体（含 reason 字段）保存在各课 <code>nlp_cache.sqlite3</code>，末尾给一处样例。</p>')

    for c in courses:
        seq = c["seq"]
        d = course_dir(seq)
        replay = load_replay(d / "replay.jsonl")
        cands = [r for r in replay if r.get("model_action") == "candidate" or r.get("gate_hit")]
        if not cands and not replay:
            page.append(f"<details><summary>{seq} · 无逐片段记录</summary><p>该课目录下没有 replay.jsonl。</p></details>")
            continue
        page.append(f"<details><summary>{seq} · 候选 {len(cands)} 段 / 片段 {len(replay)} 段"
                    f"（模型调用 {c['calls']} 次）</summary>")
        page.append("<table><thead><tr><th style='width:120px'>区间</th><th>输入文本（教师话语）</th>"
                    "<th style='width:110px'>规则判定</th><th style='width:130px'>模型判定</th>"
                    "<th style='width:70px'>耗时</th></tr></thead><tbody>")
        for r in cands[:200]:
            types = "/".join(INTENT_CN.get(t, t) for t in (r.get("model_intent_types") or [])) or "—"
            rule = "/".join(INTENT_CN.get(t, t) for t in (r.get("rule_intent_types") or [])) or "—"
            conf = r.get("model_confidence")
            conf_s = f"{conf:.2f}" if isinstance(conf, (int, float)) else "—"
            page.append(
                f'<tr><td class="n">{r.get("start_ms",0)/1000:.1f}–{r.get("end_ms",0)/1000:.1f}s</td>'
                f'<td class="txt">{html.escape((r.get("text") or "")[:160])}</td>'
                f'<td>{html.escape(rule)}</td><td>{html.escape(types)} <span class="txt">{conf_s}</span></td>'
                f'<td class="n">{r.get("elapsed_ms","—")} ms</td></tr>'
            )
        page.append("</tbody></table></details>")

    # 原始输出样例
    sample = load_cache_sample(BASE16 / "001" / "nlp_cache.sqlite3", 8)
    if sample:
        page.append("<details><summary>原始输出样例：001 课缓存中的 8 条模型响应</summary>")
        page.append("<table><thead><tr><th style='width:150px'>模型 / 时间</th><th>payload_json</th>"
                    "<th style='width:90px'>token</th></tr></thead><tbody>")
        for s in sample:
            page.append(f'<tr><td class="n">{html.escape(s["model"])}<br>{html.escape(str(s["at"]))}</td>'
                        f'<td class="txt">{html.escape(s["payload"])}</td>'
                        f'<td class="n">{s["in"]} / {s["out"]}</td></tr>')
        page.append("</tbody></table></details>")

    page.append("<footer>")
    page.append("数据来源：<code>data/labels/doubao_cost_17courses.json</code>、"
                "<code>data/replay/doubao_lite_20261111/</code>、<code>data/replay/017_full_doubao_lite_cold2_20261111/</code>。"
                "本页由 <code>scripts/build_round_report.py</code> 生成，不重跑、不补算。<br>")
    page.append("与前三份报告的关系：v3 基线 / v12 / v14 是同一门课（017）的逐版对照；本报告是 17 课规模轮，"
                "回答的是「全量跑一次要多少钱、失败在哪」。")
    page.append("</footer></div></body></html>")
    return "\n".join(page)


def main() -> int:
    text = build()
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(text, encoding="utf-8")
    print(f"已生成 {OUT.relative_to(ROOT)}（{len(text.encode('utf-8'))/1024:.0f} KB）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
