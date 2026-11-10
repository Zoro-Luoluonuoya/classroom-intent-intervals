#!/usr/bin/env python3
"""事件级 Precision/Recall：按课程 + 意图类型做 IoU 一对一匹配。

与 ``evaluate_labels.py`` 的区别：后者只判断“某个 ASR 片段是不是事件”，属于片段级；
本脚本比较人工标注的事件区间与最终 ``events.jsonl`` 中的事件区间，才对应验收口径。

匹配规则（spec 3.1）：
    - 先按 course_id + 单个 intent_type 分组；多标签事件在每个类型组内各参与一次；
    - 同组内按 IoU 从高到低贪心匹配，IoU >= 0.5；
    - 一个标注事件与一个系统事件在同一类型组内最多各匹配一次；
    - 另报匹配事件的起点/终点绝对误差中位数与 P95。

输入：
    labels: CSV 或 JSONL，字段 course_id/intent_types/start_ms/end_ms，可选 event_id、
            evidence_text、end_status。CSV 也接受 human_intent_types 列。
    events: 运行目录里的 events.jsonl；retracted 事件不参与评估。

用法：
    python3 scripts/evaluate_events.py \
        --labels data/labels/017_events_frozen.csv \
        --events data/runs/s3_full_017/<course>/events.jsonl \
        --out data/labels/017_events_eval.json
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import statistics
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from classroom_intent.models import INTENT_TYPES  # noqa: E402


@dataclass(frozen=True)
class Window:
    event_id: str
    course_id: str
    intent_type: str
    start_ms: int
    end_ms: int
    text: str = ""
    status: str = ""


@dataclass(frozen=True)
class Match:
    label: Window
    prediction: Window
    iou: float


def parse_types(value: object) -> List[str]:
    if isinstance(value, (list, tuple)):
        candidates = [str(item).strip() for item in value]
    else:
        raw = str(value or "").replace(",", ";").replace("|", ";")
        candidates = [item.strip() for item in raw.split(";")]
    result = []
    for item in candidates:
        if item and item not in result:
            result.append(item)
    return result


def _int_field(row: Dict[str, object], key: str, where: str) -> int:
    value = row.get(key)
    if value in (None, ""):
        raise ValueError(f"{where} 缺少 {key}")
    try:
        number = int(float(str(value)))
    except ValueError as exc:
        raise ValueError(f"{where} 的 {key} 不是整数：{value!r}") from exc
    if number < 0:
        raise ValueError(f"{where} 的 {key} 不能为负数：{number}")
    return number


def _make_windows(
    row: Dict[str, object],
    where: str,
    fallback_id: str,
    default_text: str = "",
) -> List[Window]:
    course_id = str(row.get("course_id") or "").strip()
    if not course_id:
        raise ValueError(f"{where} 缺少 course_id")
    start_ms = _int_field(row, "start_ms", where)
    end_ms = _int_field(row, "end_ms", where)
    if end_ms < start_ms:
        raise ValueError(f"{where} 的 end_ms 早于 start_ms")
    types_value = row.get("intent_types")
    if types_value in (None, ""):
        types_value = row.get("human_intent_types")
    types = parse_types(types_value)
    if not types:
        raise ValueError(f"{where} 缺少 intent_types")
    unknown = [item for item in types if item not in INTENT_TYPES]
    if unknown:
        raise ValueError(f"{where} 含未知意图类型：{', '.join(unknown)}")
    event_id = str(row.get("event_id") or fallback_id)
    text = str(row.get("evidence_text") or row.get("text") or default_text)
    status = str(row.get("end_status") or row.get("status") or "")
    return [
        Window(event_id, course_id, intent_type, start_ms, end_ms, text, status)
        for intent_type in types
    ]


def load_labels(path: Path) -> Tuple[List[Window], List[str]]:
    warnings: List[str] = []
    rows: List[Dict[str, object]]
    if path.suffix.lower() == ".jsonl":
        rows = []
        with path.open("r", encoding="utf-8") as handle:
            for line_no, line in enumerate(handle, 1):
                if not line.strip():
                    continue
                try:
                    payload = json.loads(line)
                except ValueError as exc:
                    raise ValueError(f"{path}:{line_no} 不是合法 JSON：{exc}") from exc
                if not isinstance(payload, dict):
                    raise ValueError(f"{path}:{line_no} 必须是 JSON 对象")
                rows.append(payload)
    elif path.suffix.lower() == ".csv":
        with path.open("r", encoding="utf-8-sig", newline="") as handle:
            rows = list(csv.DictReader(handle))
        if rows and ("segment_id" in rows[0] or "human_is_event" in rows[0]):
            raise ValueError(
                "输入是片段级标注（含 segment_id/human_is_event），不是事件级区间。"
                "请先人工合并成每个事件一行并补 event_id；本工具不把片段标签冒充事件标签。"
            )
    else:
        raise ValueError("labels 只支持 .csv 或 .jsonl")

    windows: List[Window] = []
    seen_ids = set()
    for index, row in enumerate(rows, 1):
        where = f"{path.name} 第 {index} 行"
        event_id = str(row.get("event_id") or f"label:{index}")
        if event_id in seen_ids:
            warnings.append(f"标注 event_id 重复：{event_id}；按重复事件分别计数")
        seen_ids.add(event_id)
        windows.extend(_make_windows(row, where, event_id))
    return windows, warnings


def load_events(path: Path) -> Tuple[List[Window], List[str]]:
    warnings: List[str] = []
    windows: List[Window] = []
    seen_ids = set()
    with path.open("r", encoding="utf-8") as handle:
        for line_no, line in enumerate(handle, 1):
            if not line.strip():
                continue
            payload = json.loads(line)
            if not isinstance(payload, dict):
                raise ValueError(f"{path}:{line_no} 必须是 JSON 对象")
            status = str(payload.get("status") or "")
            if status == "retracted":
                continue
            event_id = str(payload.get("event_id") or f"prediction:{line_no}")
            if event_id in seen_ids:
                warnings.append(f"预测 event_id 重复：{event_id}；按重复事件分别计数")
            seen_ids.add(event_id)

            row = dict(payload)
            if row.get("end_ms") in (None, "") and row.get("evidence"):
                evidence_ends = [
                    int(item.get("end_ms", 0))
                    for item in row["evidence"]
                    if isinstance(item, dict) and item.get("end_ms") is not None
                ]
                if evidence_ends:
                    row["end_ms"] = max(evidence_ends)
                    warnings.append(
                        f"{event_id} 没有 end_ms，暂用最后一条证据的 end_ms 评估"
                    )
            windows.extend(
                _make_windows(
                    row,
                    f"{path.name} 第 {line_no} 行",
                    event_id,
                    default_text="",
                )
            )
    return windows, warnings


def iou(left: Window, right: Window) -> float:
    intersection = max(0, min(left.end_ms, right.end_ms) - max(left.start_ms, right.start_ms))
    union = max(left.end_ms, right.end_ms) - min(left.start_ms, right.start_ms)
    if union <= 0:
        return 0.0
    return intersection / union


def match_windows(
    labels: Sequence[Window], predictions: Sequence[Window], threshold: float
) -> Tuple[List[Match], List[Window], List[Window]]:
    pairs = []
    for label_index, label in enumerate(labels):
        for prediction_index, prediction in enumerate(predictions):
            score = iou(label, prediction)
            if score >= threshold:
                pairs.append((score, label_index, prediction_index))
    pairs.sort(key=lambda item: (-item[0], item[1], item[2]))

    used_labels = set()
    used_predictions = set()
    matches: List[Match] = []
    for score, label_index, prediction_index in pairs:
        if label_index in used_labels or prediction_index in used_predictions:
            continue
        used_labels.add(label_index)
        used_predictions.add(prediction_index)
        matches.append(Match(labels[label_index], predictions[prediction_index], score))

    unmatched_labels = [
        item for index, item in enumerate(labels) if index not in used_labels
    ]
    unmatched_predictions = [
        item for index, item in enumerate(predictions) if index not in used_predictions
    ]
    return matches, unmatched_labels, unmatched_predictions


def percentile(values: Sequence[int], q: float) -> Optional[float]:
    if not values:
        return None
    ordered = sorted(values)
    # 最近秩：n=2 时 P95 取最大值，避免小样本被插值“美化”。
    rank = max(1, int(math.ceil(q * len(ordered))))
    return float(ordered[rank - 1])


def boundary_stats(matches: Sequence[Match]) -> Dict[str, object]:
    starts = [abs(item.prediction.start_ms - item.label.start_ms) for item in matches]
    ends = [abs(item.prediction.end_ms - item.label.end_ms) for item in matches]
    return {
        "matched": len(matches),
        "start_error_ms": {
            "median": statistics.median(starts) if starts else None,
            "p95": percentile(starts, 0.95),
            "max": max(starts) if starts else None,
        },
        "end_error_ms": {
            "median": statistics.median(ends) if ends else None,
            "p95": percentile(ends, 0.95),
            "max": max(ends) if ends else None,
        },
    }


def _metrics(tp: int, fp: int, fn: int) -> Dict[str, object]:
    return {
        "tp": tp,
        "fp": fp,
        "fn": fn,
        "precision": round(tp / (tp + fp), 4) if tp + fp else 0.0,
        "recall": round(tp / (tp + fn), 4) if tp + fn else 0.0,
    }


def _row(item: Window) -> Dict[str, object]:
    return {
        "event_id": item.event_id,
        "course_id": item.course_id,
        "intent_type": item.intent_type,
        "start_ms": item.start_ms,
        "end_ms": item.end_ms,
        "status": item.status,
        "text": item.text,
    }


def evaluate(
    labels: Sequence[Window], predictions: Sequence[Window], threshold: float
) -> Dict[str, object]:
    groups = sorted({item.course_id for item in labels} | {item.course_id for item in predictions})
    types = sorted({item.intent_type for item in labels} | {item.intent_type for item in predictions})
    all_matches: List[Match] = []
    all_fp: List[Window] = []
    all_fn: List[Window] = []
    by_type: Dict[str, Dict[str, object]] = {}

    for intent_type in types:
        tp = fp = fn = 0
        type_matches: List[Match] = []
        fp_rows: List[Window] = []
        fn_rows: List[Window] = []
        for course_id in groups:
            group_labels = [
                item
                for item in labels
                if item.course_id == course_id and item.intent_type == intent_type
            ]
            group_predictions = [
                item
                for item in predictions
                if item.course_id == course_id and item.intent_type == intent_type
            ]
            matches, unmatched_labels, unmatched_predictions = match_windows(
                group_labels, group_predictions, threshold
            )
            type_matches.extend(matches)
            fn_rows.extend(unmatched_labels)
            fp_rows.extend(unmatched_predictions)
        tp = len(type_matches)
        fp = len(fp_rows)
        fn = len(fn_rows)
        all_matches.extend(type_matches)
        all_fp.extend(fp_rows)
        all_fn.extend(fn_rows)
        by_type[intent_type] = _metrics(tp, fp, fn)

    overall = _metrics(len(all_matches), len(all_fp), len(all_fn))
    return {
        "iou_threshold": threshold,
        "label_windows": len(labels),
        "prediction_windows": len(predictions),
        "courses": len(groups),
        "overall": overall,
        "by_intent_type": by_type,
        "boundary_error_ms": boundary_stats(all_matches),
        "fp": [_row(item) for item in all_fp],
        "fn": [_row(item) for item in all_fn],
        "matches": [
            {
                "label_event_id": item.label.event_id,
                "prediction_event_id": item.prediction.event_id,
                "course_id": item.label.course_id,
                "intent_type": item.label.intent_type,
                "iou": round(item.iou, 4),
                "label_start_ms": item.label.start_ms,
                "label_end_ms": item.label.end_ms,
                "prediction_start_ms": item.prediction.start_ms,
                "prediction_end_ms": item.prediction.end_ms,
            }
            for item in all_matches
        ],
    }


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="事件级 IoU P/R 评估")
    parser.add_argument("--labels", required=True, help="事件级标注 CSV/JSONL")
    parser.add_argument("--events", required=True, help="最终 events.jsonl")
    parser.add_argument("--iou", type=float, default=0.5, help="匹配阈值，默认 0.5")
    parser.add_argument("--out", default="", help="可选：写入 JSON 结果")
    args = parser.parse_args(argv)

    if not 0 < args.iou <= 1:
        print("--iou 必须在 (0, 1] 内", file=sys.stderr)
        return 2
    try:
        labels, label_warnings = load_labels(Path(args.labels))
        predictions, event_warnings = load_events(Path(args.events))
        result = evaluate(labels, predictions, args.iou)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"[错误] {exc}", file=sys.stderr)
        return 2

    result["labels"] = str(Path(args.labels).resolve())
    result["events"] = str(Path(args.events).resolve())
    result["warnings"] = label_warnings + event_warnings
    payload = json.dumps(result, ensure_ascii=False, indent=2)
    if args.out:
        Path(args.out).write_text(payload + "\n", encoding="utf-8")
    print(payload)
    return 0


if __name__ == "__main__":
    sys.exit(main())
