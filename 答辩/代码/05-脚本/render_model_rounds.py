#!/usr/bin/env python3
"""Render the three model-round HTML reports from existing replay/label artifacts.

No ASR or model calls are made. Raw model payloads are looked up in the existing
NLP cache by rebuilding the same 20-second window that produced the decision.
"""
from __future__ import annotations

import hashlib
import html
import json
import sqlite3
import sys
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

from evaluate_events import evaluate, load_events, load_labels  # noqa: E402
from classroom_intent.nlp import build_window  # noqa: E402
from classroom_intent.models import TranscriptSegment  # noqa: E402

COURSE = "e09248d0663b4773a3c2c24a599dfe7c"
SEGMENTS = ROOT / "data/runs/s3_full_017_pacer" / COURSE / "segments.jsonl"
LABELS_FULL = ROOT / "data/labels/017_doubao_labels_all.jsonl"
LABELS_1200 = ROOT / "data/labels/017_events_frozen.csv"
REPORT_DIR = ROOT / "docs/reports"


def load_segments(path: Path) -> List[TranscriptSegment]:
    rows = []
    for line in path.open(encoding="utf-8"):
        if not line.strip():
            continue
        item = json.loads(line)
        if not item.get("stable") or not str(item.get("text", "")).strip():
            continue
        rows.append(
            TranscriptSegment(
                course_id=item["course_id"],
                voice_id=item.get("voice_id", ""),
                index=int(item.get("index", 0)),
                start_ms=int(item["start_ms"]),
                end_ms=int(item["end_ms"]),
                text=item["text"],
                stable=bool(item.get("stable")),
                final=bool(item.get("final", False)),
            )
        )
    rows.sort(key=lambda item: (item.start_ms, item.end_ms))
    return rows


def load_decisions(path: Path) -> Dict[str, dict]:
    rows = {}
    for line in path.open(encoding="utf-8"):
        if not line.strip():
            continue
        item = json.loads(line)
        rows[item["segment_id"]] = item
    return rows


def load_event_texts(path: Path) -> Dict[str, str]:
    result = {}
    for line in path.open(encoding="utf-8"):
        if not line.strip():
            continue
        item = json.loads(line)
        texts = [
            str(ev.get("text", ""))
            for ev in item.get("evidence", [])
            if isinstance(ev, dict) and ev.get("text")
        ]
        result[item["event_id"]] = " || ".join(texts)
    return result


def cache_payload(
    cache_path: Path,
    model: str,
    prompt_version: str,
    segments: Sequence[TranscriptSegment],
    segment: TranscriptSegment,
) -> Optional[dict]:
    if not cache_path.exists():
        return None
    history = [
        item
        for item in segments
        if item.segment_id != segment.segment_id and item.end_ms <= segment.end_ms
    ]
    window = build_window(history, segment, 20_000, 5)
    raw = json.dumps(
        {"model": model, "prompt_version": prompt_version, "window": window},
        ensure_ascii=False,
        sort_keys=True,
    )
    key = hashlib.sha256(raw.encode("utf-8")).hexdigest()
    with sqlite3.connect(cache_path) as conn:
        row = conn.execute(
            "SELECT payload_json FROM nlp_cache WHERE cache_key = ?", (key,)
        ).fetchone()
    if not row:
        return None
    try:
        return json.loads(row[0])
    except json.JSONDecodeError:
        return {"raw": row[0]}


def model_output(
    cache_path: Path,
    model: str,
    prompt_version: str,
    segments: Sequence[TranscriptSegment],
    segment: Optional[TranscriptSegment],
    decision: dict,
) -> dict:
    payload = (
        cache_payload(cache_path, model, prompt_version, segments, segment)
        if segment is not None
        else None
    )
    if payload is None:
        if decision.get("gate_hit") is False:
            payload = {"model_called": False, "note": "规则直通，未进入模型"}
        elif decision.get("model_action") in (None, "none"):
            payload = {"model_called": False, "note": "未调用模型或判定为 none；原始 payload 不在缓存"}
        else:
            payload = {"model_called": True, "note": "已调用模型，但原始 payload 未在缓存中找到"}
    return {
        "model_action": decision.get("model_action"),
        "model_intent_types": decision.get("model_intent_types"),
        "model_confidence": decision.get("model_confidence"),
        "raw_payload": payload,
    }


def fmt_ms(ms: int) -> str:
    total = int(ms)
    minutes, rem = divmod(total, 60_000)
    seconds, millis = divmod(rem, 1_000)
    return f"{minutes}:{seconds:02d}.{millis:03d}s"


def pct(value: float) -> str:
    return f"{value * 100:.2f}%"


def esc(value: object) -> str:
    return html.escape(str(value), quote=True)


def json_block(value: object) -> str:
    return esc(json.dumps(value, ensure_ascii=False, indent=2))


def event_rows(events_path: Path) -> List[dict]:
    return [json.loads(line) for line in events_path.open(encoding="utf-8") if line.strip()]


def render_round(spec: dict) -> Path:
    labels_full, _ = load_labels(LABELS_FULL)
    labels_1200, _ = load_labels(LABELS_1200)
    events_full, _ = load_events(spec["events"])
    events_1200 = events_full
    if spec.get("events_1200"):
        events_1200, _ = load_events(spec["events_1200"])
    eval_full = evaluate(labels_full, events_full, 0.5)
    eval_1200 = evaluate(labels_1200, events_1200, 0.5)

    segments = load_segments(SEGMENTS)
    segment_by_id = {item.segment_id: item for item in segments}
    decisions = load_decisions(spec["decisions"])
    event_text = load_event_texts(spec["events"])
    if spec.get("events_1200"):
        event_text.update(load_event_texts(spec["events_1200"]))

    overall = eval_full["overall"]
    by_type = eval_full["by_intent_type"]
    boundary = eval_full["boundary_error_ms"]

    fp_html = []
    for row in eval_full["fp"]:
        event_id = row["event_id"]
        text = event_text.get(event_id, row.get("text", ""))
        detail = []
        for ev in spec.get("event_index", {}).get(event_id, []):
            seg = segment_by_id.get(ev["segment_id"])
            decision = decisions.get(ev["segment_id"], {})
            output = model_output(
                spec["cache"], spec["model"], spec["prompt"], segments, seg, decision
            )
            detail.append(
                f"""
                <div class="evidence">
                  <div class="muted">{fmt_ms(ev['start_ms'])}–{fmt_ms(ev['end_ms'])} · {esc(ev['segment_id'])}</div>
                  <div class="text">{esc(ev.get('text', ''))}</div>
                  <pre>{json_block(output)}</pre>
                </div>
                """
            )
        fp_html.append(
            f"""
            <details class="case bad">
              <summary><b>FP</b> {fmt_ms(row['start_ms'])}–{fmt_ms(row['end_ms'])} · {esc(row['intent_type'])}</summary>
              <p class="text">{esc(text)}</p>
              {''.join(detail) or '<p class="muted">该预测事件没有可关联的稳定片段证据。</p>'}
            </details>
            """
        )

    fn_html = []
    for row in eval_full["fn"]:
        label_text = row.get("text", "")
        overlap = [
            item
            for item in segments
            if item.start_ms < row["end_ms"] and item.end_ms > row["start_ms"]
        ]
        detail = []
        for seg in overlap:
            decision = decisions.get(seg.segment_id, {})
            output = model_output(
                spec["cache"], spec["model"], spec["prompt"], segments, seg, decision
            )
            detail.append(
                f"""
                <div class="evidence">
                  <div class="muted">{fmt_ms(seg.start_ms)}–{fmt_ms(seg.end_ms)} · {esc(seg.segment_id)}</div>
                  <div class="text">{esc(seg.text)}</div>
                  <pre>{json_block(output)}</pre>
                </div>
                """
            )
        fn_html.append(
            f"""
            <details class="case bad">
              <summary><b>FN</b> {fmt_ms(row['start_ms'])}–{fmt_ms(row['end_ms'])} · {esc(row['intent_type'])}</summary>
              <p class="text">{esc(label_text) or '标注未附原文。'}</p>
              {''.join(detail) or '<p class="muted">标注区间内没有稳定片段。</p>'}
            </details>
            """
        )

    event_details = []
    for event in event_rows(spec["events"]):
        evidence = event.get("evidence", [])
        evidence_html = []
        for ev in evidence:
            seg = segment_by_id.get(ev.get("segment_id", ""))
            decision = decisions.get(ev.get("segment_id", ""), {})
            output = model_output(
                spec["cache"], spec["model"], spec["prompt"], segments, seg, decision
            )
            evidence_html.append(
                f"""
                <div class="evidence">
                  <div class="muted">{fmt_ms(ev.get('start_ms', 0))}–{fmt_ms(ev.get('end_ms', 0))} · {esc(ev.get('segment_id', ''))}</div>
                  <div class="blocklabel">输入片段原文</div>
                  <div class="text">{esc(ev.get('text', ''))}</div>
                  <div class="blocklabel">模型原始输出（解析后 + 缓存 payload）</div>
                  <pre>{json_block(output)}</pre>
                </div>
                """
            )
        event_details.append(
            f"""
            <details>
              <summary>{fmt_ms(event['start_ms'])}–{fmt_ms(event['end_ms'])} · {esc(', '.join(event.get('intent_types', [])))} · {esc(event.get('status', ''))}</summary>
              <div class="blocklabel">程序处理后结果</div>
              <pre>{json_block({'event_id': event.get('event_id'), 'start_ms': event.get('start_ms'), 'end_ms': event.get('end_ms'), 'intent_types': event.get('intent_types'), 'status': event.get('status'), 'confidence': event.get('confidence'), 'evidence_count': len(evidence)})}</pre>
              {''.join(evidence_html)}
            </details>
            """
        )

    type_rows = []
    for intent_type, values in sorted(by_type.items()):
        type_rows.append(
            f"<tr><td>{esc(intent_type)}</td><td>{values['tp']}</td><td>{values['fp']}</td><td>{values['fn']}</td><td>{pct(values['precision'])}</td><td>{pct(values['recall'])}</td></tr>"
        )

    change_items = "".join(f"<li>{esc(item)}</li>" for item in spec["changes"])
    note_items = "".join(f"<li>{esc(item)}</li>" for item in spec.get("notes", []))

    html_doc = f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{esc(spec['title'])} · 017 模型轮次报告</title>
<style>
:root {{ --bg:#f6f7fb; --card:#fff; --ink:#18202b; --muted:#667085; --line:#e4e7ec; --blue:#1d4ed8; --green:#067647; --red:#b42318; --amber:#b54708; }}
* {{ box-sizing:border-box; }}
body {{ margin:0; background:var(--bg); color:var(--ink); font:14px/1.65 -apple-system,BlinkMacSystemFont,"Segoe UI","PingFang SC",sans-serif; }}
main {{ max-width:1120px; margin:0 auto; padding:32px 20px 64px; }}
header {{ background:linear-gradient(135deg,#0f172a,#1d4ed8); color:#fff; border-radius:18px; padding:28px 30px; }}
header h1 {{ margin:0 0 6px; font-size:28px; }}
header p {{ margin:0; color:#dbeafe; }}
.kpis {{ display:grid; grid-template-columns:repeat(6,1fr); gap:12px; margin:18px 0; }}
.kpi {{ background:var(--card); border:1px solid var(--line); border-radius:14px; padding:14px; }}
.kpi .label {{ color:var(--muted); font-size:12px; }}
.kpi .value {{ font-size:24px; font-weight:700; margin-top:2px; }}
.card {{ background:var(--card); border:1px solid var(--line); border-radius:16px; padding:22px; margin:16px 0; }}
h2 {{ margin:0 0 10px; font-size:19px; }}
h3 {{ margin:18px 0 8px; font-size:15px; }}
table {{ width:100%; border-collapse:collapse; margin:10px 0; }}
th,td {{ border-bottom:1px solid var(--line); padding:8px 10px; text-align:left; }}
th {{ background:#f9fafb; color:var(--muted); font-weight:600; }}
.num {{ text-align:right; font-variant-numeric:tabular-nums; }}
.muted {{ color:var(--muted); }}
.text {{ background:#f9fafb; border-left:3px solid #c7d2fe; padding:8px 10px; margin:6px 0; white-space:pre-wrap; }}
pre {{ background:#0f172a; color:#e2e8f0; padding:12px; border-radius:10px; overflow:auto; font-size:12px; }}
details {{ border:1px solid var(--line); border-radius:12px; padding:10px 12px; margin:10px 0; background:#fff; }}
details summary {{ cursor:pointer; font-weight:600; }}
details.case.bad {{ border-left:4px solid var(--red); }}
.evidence {{ border-top:1px dashed var(--line); padding-top:8px; margin-top:8px; }}
.blocklabel {{ color:var(--muted); font-size:12px; margin-top:8px; text-transform:uppercase; letter-spacing:.04em; }}
.pill {{ display:inline-block; border-radius:999px; padding:2px 8px; background:#eef2ff; color:#3730a3; font-size:12px; }}
ul {{ margin:6px 0 0 18px; padding:0; }}
li {{ margin:3px 0; }}
.warn {{ background:#fffaeb; border:1px solid #fedf89; color:#93370d; border-radius:12px; padding:12px 14px; }}
@media(max-width:800px) {{ .kpis {{ grid-template-columns:repeat(3,1fr); }} }}
</style>
</head>
<body>
<main>
<header>
  <h1>{esc(spec['title'])}</h1>
  <p>{esc(spec['subtitle'])}</p>
</header>

<div class="kpis">
  <div class="kpi"><div class="label">TP</div><div class="value" style="color:var(--green)">{overall['tp']}</div></div>
  <div class="kpi"><div class="label">FP</div><div class="value" style="color:var(--red)">{overall['fp']}</div></div>
  <div class="kpi"><div class="label">FN</div><div class="value" style="color:var(--amber)">{overall['fn']}</div></div>
  <div class="kpi"><div class="label">Precision</div><div class="value">{pct(overall['precision'])}</div></div>
  <div class="kpi"><div class="label">Recall</div><div class="value">{pct(overall['recall'])}</div></div>
  <div class="kpi"><div class="label">事件 / 标注窗口</div><div class="value">{eval_full['prediction_windows']} / {eval_full['label_windows']}</div></div>
</div>

<section class="card">
<h2>1. 测试场景</h2>
<p>课程 017，完整音频 33:52，152 个稳定 ASR 片段。事件级评估使用 IoU ≥ 0.5 的一对一匹配；多标签事件在每个“课程 + 意图”窗口各参与一次。人工标注共 32 个唯一事件，展开为 34 个标注窗口。</p>
<p class="muted">数据来源：{esc(spec['labels_note'])}</p>
</section>

<section class="card">
<h2>2. Prompt 版本</h2>
<table>
<tr><th>项目</th><th>值</th></tr>
<tr><td>门控</td><td>{esc(spec['gate'])}</td></tr>
<tr><td>Prompt</td><td>{esc(spec['prompt_label'])}</td></tr>
<tr><td>模型</td><td>{esc(spec['model_label'])}</td></tr>
<tr><td>运行目录</td><td><code>{esc(spec['run_dir'])}</code></td></tr>
</table>
</section>

<section class="card">
<h2>3. 本轮改动</h2>
<ul>{change_items}</ul>
</section>

<section class="card">
<h2>4. 结果</h2>
<table>
<tr><th>意图类型</th><th>TP</th><th>FP</th><th>FN</th><th>Precision</th><th>Recall</th></tr>
{''.join(type_rows)}
<tr><th>总体</th><th>{overall['tp']}</th><th>{overall['fp']}</th><th>{overall['fn']}</th><th>{pct(overall['precision'])}</th><th>{pct(overall['recall'])}</th></tr>
</table>
<p class="muted">边界误差（匹配事件）：起点中位数 {boundary['start_error_ms']['median']} ms / P95 {boundary['start_error_ms']['p95']} ms；终点中位数 {boundary['end_error_ms']['median']} ms / P95 {boundary['end_error_ms']['p95']} ms。</p>
<h3>同口径 0–1200s 对照</h3>
<table>
<tr><th>TP</th><th>FP</th><th>FN</th><th>Precision</th><th>Recall</th></tr>
<tr><td>{eval_1200['overall']['tp']}</td><td>{eval_1200['overall']['fp']}</td><td>{eval_1200['overall']['fn']}</td><td>{pct(eval_1200['overall']['precision'])}</td><td>{pct(eval_1200['overall']['recall'])}</td></tr>
</table>
</section>

<section class="card">
<h2>5. 失败案例</h2>
<p class="muted">FP 为系统输出但人工判非互动；FN 为人工判互动但系统漏掉。展开可看输入原文、模型输出与处理后结果。</p>
<h3>FP（{len(fp_html)}）</h3>
{''.join(fp_html) or '<p class="muted">无 FP。</p>'}
<h3>FN（{len(fn_html)}）</h3>
{''.join(fn_html) or '<p class="muted">无 FN。</p>'}
</section>

<section class="card">
<h2>6. 耗时与费用</h2>
<table>
<tr><th>指标</th><th>值</th></tr>
<tr><td>模型调用</td><td>{spec['calls']}</td></tr>
<tr><td>缓存命中</td><td>{spec['cache_hits']}</td></tr>
<tr><td>模型总耗时</td><td>{spec['model_latency']}</td></tr>
<tr><td>最大单次</td><td>{spec['max_latency']}</td></tr>
<tr><td>回放墙钟</td><td>{spec['wall']}</td></tr>
<tr><td>本轮费用</td><td>{spec['cost']}</td></tr>
</table>
<p class="muted">{esc(spec['cost_note'])}</p>
</section>

<section class="card">
<h2>7. 事件明细（折叠）</h2>
<p class="muted">每条事件均可展开：输入片段原文、模型原始输出（解析后与缓存 payload）、程序处理后结果。</p>
{''.join(event_details) or '<p class="muted">无事件。</p>'}
</section>

<section class="card">
<h2>8. 口径说明</h2>
<div class="warn">{''.join(note_items)}</div>
</section>
</main>
</body>
</html>
"""
    out = REPORT_DIR / spec["filename"]
    out.write_text(html_doc, encoding="utf-8")
    return out


def main() -> int:
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    specs = [
        {
            "title": "v3 基线",
            "subtitle": "v3 门控 + prompt v3；017 全课事件级回顾",
            "filename": "v3-baseline.html",
            "run_dir": "data/replay/017_gatev3_promptv3",
            "events": ROOT / "data/replay/017_gatev3_promptv3/fsm" / COURSE / "events.jsonl",
            "events_1200": ROOT / "data/replay/017_det_final/events_0-1200.jsonl",
            "decisions": ROOT / "data/labels/017_decisions_v8.jsonl",
            "cache": ROOT / "data/replay/017_gatev3_promptv3/nlp_cache.sqlite3",
            "model": "OPENAI_GPT_35",
            "prompt": "nlp-intent-v3",
            "gate": "v3（任意疑问词进入模型，事务在子句级排除）",
            "prompt_label": "nlp-intent-v3",
            "model_label": "平台 OPENAI_GPT_35",
            "labels_note": "data/labels/017_doubao_labels_all.jsonl；0–1200 对照使用 data/labels/017_events_frozen.csv",
            "changes": [
                "v3 门控 + prompt v3：任意疑问词可进入模型，修复 v1/v2 的大量漏召回。",
                "本轮尚无 v12 的任务说明/确认语过滤、相邻问题拆分、点名站立映射。",
                "0–1200 对照使用 det_final 的确定性边界收口，便于与 v12/v14 同一批标注比较。",
            ],
            "calls": 75,
            "cache_hits": 0,
            "model_latency": "98.213 s",
            "max_latency": "4.657 s",
            "wall": "98.585 s",
            "cost": "≈ 0.0372 元",
            "cost_note": "按 60,471 input tokens、2,823 output tokens 及当前默认单价（0.48 / 2.88 元每百万 token）估算；原始运行未单独记录账单。",
            "notes": [
                "全课 34 窗口的 8/17/26 反映的是 v3 原始事件粒度与单标签输出，不是 v3 模型单独的分类能力；0–1200 的 23/4/2 才是与 v12/v14 同一批标注的可比口径。",
                "v3 输出只有 invite_answer_unspecified，stand/hand 类型尚未进入规则与 Prompt，因此全课按意图组展开时会产生大量 FN。",
            ],
        },
        {
            "title": "v12",
            "subtitle": "v12 规则集；017 全课 34 窗口",
            "filename": "v12.html",
            "run_dir": "data/replay/017_full_v12",
            "events": ROOT / "data/replay/017_full_v12/fsm" / COURSE / "events.jsonl",
            "decisions": ROOT / "data/replay/017_full_v12/replay.jsonl",
            "cache": ROOT / "data/cache/nlp_cache.sqlite3",
            "model": "OPENAI_GPT_35",
            "prompt": "nlp-intent-v3",
            "gate": "v3",
            "prompt_label": "nlp-intent-v3（模型判定缓存复用）",
            "model_label": "平台 OPENAI_GPT_35（本轮 0 次新调用）",
            "labels_note": "data/labels/017_doubao_labels_all.jsonl（32 唯一事件 / 34 窗口）",
            "changes": [
                "长片段二次分割与教师话语过滤（D-019）。",
                "相邻问题拆分与强确认语收尾（D-020）。",
                "点名应答升级、问句串起点裁剪（D-022）。",
                "本轮是纯规则重放：102 次缓存命中、0 次模型调用，不新增模型费用。",
            ],
            "calls": 0,
            "cache_hits": 102,
            "model_latency": "0 s（缓存命中）",
            "max_latency": "0 s",
            "wall": "0.172 s",
            "cost": "0.000000 元增量",
            "cost_note": "本轮只重放已有模型判定，不产生新的模型调用费用；模型费用已发生在基准轮。",
            "notes": [
                "v12 的 6 条 FP 集中在课堂事务、任务说明、简单确认语；这是 v14 的主要修复对象。",
                "0–1200 对照为 25/2/0（P 92.59% / R 100%），与 v3 的 23/4/2 使用同一冻结标注。",
            ],
        },
        {
            "title": "v14",
            "subtitle": "v14 精度修复；017 全课 34 窗口",
            "filename": "v14.html",
            "run_dir": "data/replay/017_full_v14",
            "events": ROOT / "data/replay/017_full_v14/fsm" / COURSE / "events.jsonl",
            "decisions": ROOT / "data/replay/017_full_v14/replay.jsonl",
            "cache": ROOT / "data/cache/nlp_cache.sqlite3",
            "model": "OPENAI_GPT_35",
            "prompt": "nlp-intent-v3",
            "gate": "v3",
            "prompt_label": "nlp-intent-v3（模型判定缓存复用）",
            "model_label": "平台 OPENAI_GPT_35（本轮 0 次新调用）",
            "labels_note": "data/labels/017_doubao_labels_all.jsonl（32 唯一事件 / 34 窗口）",
            "changes": [
                "任务说明判据：现在开始写/拿出单行本/翻开书/根据……写出……第一个。",
                "题目过渡判据：接下来/现在 + 第 N 题，且没有真实邀请动作。",
                "短确认句判据：长度 ≤26、以吗/吧结尾、无你/谁/大家/同学/请。",
                "FSM 将任务过渡句作为只闭合、不生成事件的边界。",
            ],
            "calls": 0,
            "cache_hits": 102,
            "model_latency": "0 s（缓存命中）",
            "max_latency": "0 s",
            "wall": "0.227 s",
            "cost": "0.000000 元增量",
            "cost_note": "本轮只重放已有模型判定，不产生新的模型调用费用；模型费用已发生在基准轮。",
            "notes": [
                "v14 把 017 全课 FP 从 6 条降到 1 条，P 从 83.8% 提升到 96.9%；R 保持 91.2%。",
                "剩余 FP 是 ASR 噪声短句“还个人前面，你觉得这这结果吗？但是你非不。”；剩余 3 条 FN 均为 1200–1800s 的长混合片段/站立类。",
                "0–1200 对照为 25/0/0（P 100% / R 100%）。",
            ],
        },
    ]
    for spec in specs:
        # event_index: event_id -> evidence rows, needed for FP details
        index = {}
        for item in event_rows(spec["events"]):
            index[item["event_id"]] = item.get("evidence", [])
        spec["event_index"] = index
        out = render_round(spec)
        print(out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
