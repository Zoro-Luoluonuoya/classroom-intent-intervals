#!/usr/bin/env python3
"""用冻结的人工片段标注评估回放结果（片段级 TP/FP/FN）。

用法：
    python3 scripts/evaluate_labels.py \
        --labels data/labels/017_0-600s_frozen.csv \
        --pred data/replay/017_gatev3_promptv3/replay.jsonl
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def parse_types(value: str) -> set:
    return {item.strip() for item in (value or "").replace(",", ";").split(";") if item.strip()}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="冻结标注 vs 回放结果")
    parser.add_argument("--labels", required=True)
    parser.add_argument("--pred", required=True)
    parser.add_argument("--out", default="")
    args = parser.parse_args(argv)

    with Path(args.labels).open("r", encoding="utf-8-sig") as handle:
        label_rows = list(csv.DictReader(handle))
    missing = [row["segment_id"] for row in label_rows if row.get("human_is_event") not in ("0", "1")]
    if missing:
        raise SystemExit(f"有 {len(missing)} 行未填 human_is_event，标注未冻结")

    predictions = {}
    with Path(args.pred).open("r", encoding="utf-8") as handle:
        for line in handle:
            if not line.strip():
                continue
            row = json.loads(line)
            predictions[row["segment_id"]] = row

    overall = Counter()
    by_type = {}
    fp_rows = []
    fn_rows = []
    for row in label_rows:
        segment_id = row["segment_id"]
        pred = predictions.get(segment_id)
        if pred is None:
            raise SystemExit(f"回放结果缺少片段：{segment_id}")
        truth = row["human_is_event"] == "1"
        predicted = pred.get("model_action") == "candidate"
        truth_types = parse_types(row.get("human_intent_types", ""))
        pred_types = set(pred.get("model_intent_types") or [])
        if truth and predicted:
            overall["tp"] += 1
        elif predicted:
            overall["fp"] += 1
            fp_rows.append({"segment_id": segment_id, "start_ms": row["start_ms"], "text": row["text"]})
        elif truth:
            overall["fn"] += 1
            fn_rows.append({"segment_id": segment_id, "start_ms": row["start_ms"], "text": row["text"]})

        for intent_type in sorted(truth_types | pred_types):
            bucket = by_type.setdefault(intent_type, Counter())
            in_truth = intent_type in truth_types
            in_pred = intent_type in pred_types
            if in_truth and in_pred:
                bucket["tp"] += 1
            elif in_pred:
                bucket["fp"] += 1
            elif in_truth:
                bucket["fn"] += 1

    tp, fp, fn = overall["tp"], overall["fp"], overall["fn"]
    result = {
        "labels": str(Path(args.labels).resolve()),
        "pred": str(Path(args.pred).resolve()),
        "segments": len(label_rows),
        "positives": sum(1 for row in label_rows if row["human_is_event"] == "1"),
        "overall": {
            "tp": tp,
            "fp": fp,
            "fn": fn,
            "precision": round(tp / (tp + fp), 3) if tp + fp else 0.0,
            "recall": round(tp / (tp + fn), 3) if tp + fn else 0.0,
        },
        "by_intent_type": {
            key: {
                "tp": value["tp"],
                "fp": value["fp"],
                "fn": value["fn"],
                "precision": round(value["tp"] / (value["tp"] + value["fp"]), 3)
                if value["tp"] + value["fp"]
                else 0.0,
                "recall": round(value["tp"] / (value["tp"] + value["fn"]), 3)
                if value["tp"] + value["fn"]
                else 0.0,
            }
            for key, value in sorted(by_type.items())
        },
        "fp_rows": fp_rows,
        "fn_rows": fn_rows,
    }
    payload = json.dumps(result, ensure_ascii=False, indent=2)
    if args.out:
        Path(args.out).write_text(payload + "\n", encoding="utf-8")
    print(payload)
    return 0


if __name__ == "__main__":
    sys.exit(main())
