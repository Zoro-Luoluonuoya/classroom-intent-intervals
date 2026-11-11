#!/usr/bin/env python3
"""Read-only sensitivity check for 017 name-inheritance labels.

The script never writes to data/labels or data/runs.  It reconstructs the 21
predictions from the frozen evaluation JSON (matches + FP rows), verifies that
the reconstruction reproduces the published baseline, then evaluates copies of
the labels with selected stand events downgraded to answer-invitation-only.
"""

from __future__ import annotations

import csv
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable


ROOT = Path(__file__).resolve().parents[3]
LABELS = ROOT / "data/labels/017_events_frozen.csv"
EVAL = ROOT / "data/labels/017_events_eval_0-1200.json"
OUT = Path(__file__).resolve().parent

STAND = "invite_stand_answer"
UNSPECIFIED = "invite_answer_unspecified"


@dataclass(frozen=True)
class Window:
    event_id: str
    course_id: str
    intent_type: str
    start_ms: int
    end_ms: int


# Strict rule: current event is stand, its evidence_text has no person name,
# and a named student appears in the immediately preceding event/lead-in.
STRICT_CANDIDATES = {
    "0005": {
        "r_id": "R3",
        "basis": "上一事件 0004 的 review_note 点名魏云清；本条 text 无姓名",
    },
    "0007": {
        "r_id": "R4",
        "basis": "上一事件 0006 的 text 含朱雨辰；本条 text 无姓名",
    },
    "0018": {
        "r_id": "R5",
        "basis": "紧邻前文/边界点名李先生；本条 text 仅为‘对不对？’",
    },
}

# Sibling rule (not included in strict count): no name anywhere, stand inferred
# solely from "one student answers".  Kept as a separate sensitivity variant.
SIBLING_CANDIDATES = {
    "0014": {
        "r_id": "R7",
        "basis": "正文和 note 均无姓名；以‘单个学生复述’推断站立",
    }
}


def iou(left: Window, right: Window) -> float:
    intersection = max(
        0, min(left.end_ms, right.end_ms) - max(left.start_ms, right.start_ms)
    )
    union = max(left.end_ms, right.end_ms) - min(left.start_ms, right.start_ms)
    return intersection / union if union > 0 else 0.0


def match_windows(
    labels: list[Window], predictions: list[Window], threshold: float = 0.5
) -> tuple[list[tuple[Window, Window, float]], list[Window], list[Window]]:
    pairs = []
    for label_index, label in enumerate(labels):
        for prediction_index, prediction in enumerate(predictions):
            score = iou(label, prediction)
            if score >= threshold:
                pairs.append((score, label_index, prediction_index))
    pairs.sort(key=lambda item: (-item[0], item[1], item[2]))

    used_labels: set[int] = set()
    used_predictions: set[int] = set()
    matches = []
    for score, label_index, prediction_index in pairs:
        if label_index in used_labels or prediction_index in used_predictions:
            continue
        used_labels.add(label_index)
        used_predictions.add(prediction_index)
        matches.append((labels[label_index], predictions[prediction_index], score))

    unmatched_labels = [
        item for index, item in enumerate(labels) if index not in used_labels
    ]
    unmatched_predictions = [
        item for index, item in enumerate(predictions) if index not in used_predictions
    ]
    return matches, unmatched_labels, unmatched_predictions


def evaluate(labels: list[Window], predictions: list[Window]) -> dict[str, object]:
    by_type: dict[str, dict[str, int]] = {}
    all_matches: list[tuple[Window, Window, float]] = []
    all_fp: list[Window] = []
    all_fn: list[Window] = []
    types = sorted({item.intent_type for item in labels} | {item.intent_type for item in predictions})
    courses = sorted({item.course_id for item in labels} | {item.course_id for item in predictions})

    for intent_type in types:
        type_matches = []
        type_fp = []
        type_fn = []
        for course_id in courses:
            matches, unmatched_labels, unmatched_predictions = match_windows(
                [
                    item
                    for item in labels
                    if item.intent_type == intent_type and item.course_id == course_id
                ],
                [
                    item
                    for item in predictions
                    if item.intent_type == intent_type and item.course_id == course_id
                ],
            )
            type_matches.extend(matches)
            type_fn.extend(unmatched_labels)
            type_fp.extend(unmatched_predictions)
        by_type[intent_type] = {
            "tp": len(type_matches),
            "fp": len(type_fp),
            "fn": len(type_fn),
            "precision": round(len(type_matches) / (len(type_matches) + len(type_fp)), 4)
            if type_matches or type_fp
            else 0.0,
            "recall": round(len(type_matches) / (len(type_matches) + len(type_fn)), 4)
            if type_matches or type_fn
            else 0.0,
        }
        all_matches.extend(type_matches)
        all_fp.extend(type_fp)
        all_fn.extend(type_fn)

    tp, fp, fn = len(all_matches), len(all_fp), len(all_fn)
    return {
        "overall": {
            "tp": tp,
            "fp": fp,
            "fn": fn,
            "precision": round(tp / (tp + fp), 4) if tp + fp else 0.0,
            "recall": round(tp / (tp + fn), 4) if tp + fn else 0.0,
        },
        "by_intent_type": by_type,
        "matches": [
            {
                "label_event_id": label.event_id,
                "prediction_event_id": prediction.event_id,
                "intent_type": label.intent_type,
                "iou": round(score, 4),
            }
            for label, prediction, score in all_matches
        ],
        "fp_event_ids": [item.event_id for item in all_fp],
        "fn_event_ids": [item.event_id for item in all_fn],
    }


def event_number(event_id: str) -> str:
    return event_id.rsplit(":", 1)[-1]


def load_labels() -> tuple[list[dict[str, str]], list[Window]]:
    with LABELS.open("r", encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.DictReader(handle))
    windows = [
        Window(
            row["event_id"],
            row["course_id"],
            row["intent_types"],
            int(row["start_ms"]),
            int(row["end_ms"]),
        )
        for row in rows
    ]
    return rows, windows


def load_predictions() -> list[Window]:
    payload = json.loads(EVAL.read_text(encoding="utf-8"))
    predictions = [
        Window(
            item["prediction_event_id"],
            item["course_id"],
            item["intent_type"],
            int(item["prediction_start_ms"]),
            int(item["prediction_end_ms"]),
        )
        for item in payload["matches"]
    ]
    predictions.extend(
        Window(
            item["event_id"],
            item["course_id"],
            item["intent_type"],
            int(item["start_ms"]),
            int(item["end_ms"]),
        )
        for item in payload["fp"]
    )
    expected = payload["prediction_windows"]
    if len(predictions) != expected or len({item.event_id for item in predictions}) != expected:
        raise RuntimeError(
            f"预测重建失败：得到 {len(predictions)} 条，eval 记录 {expected} 条"
        )
    return predictions


def variant_windows(labels: Iterable[Window], changed: set[str]) -> list[Window]:
    result = []
    for item in labels:
        if event_number(item.event_id) in changed and item.intent_type == STAND:
            result.append(
                Window(
                    item.event_id,
                    item.course_id,
                    UNSPECIFIED,
                    item.start_ms,
                    item.end_ms,
                )
            )
        else:
            result.append(item)
    return result


def write_candidates(rows: list[dict[str, str]]) -> None:
    by_number = {event_number(row["event_id"]): row for row in rows}
    path = OUT / "candidates.csv"
    fields = [
        "event_number",
        "r_id",
        "start_ms",
        "end_ms",
        "evidence_text",
        "current_intent_type",
        "strict_rule_hit",
        "basis",
    ]
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        for number, meta in {**STRICT_CANDIDATES, **SIBLING_CANDIDATES}.items():
            row = by_number[number]
            writer.writerow(
                {
                    "event_number": number,
                    "r_id": meta["r_id"],
                    "start_ms": row["start_ms"],
                    "end_ms": row["end_ms"],
                    "evidence_text": row["evidence_text"],
                    "current_intent_type": row["intent_types"],
                    "strict_rule_hit": "1" if number in STRICT_CANDIDATES else "0",
                    "basis": meta["basis"],
                }
            )


def write_variant(rows: list[dict[str, str]]) -> None:
    path = OUT / "017_events_frozen_variant_naming.csv"
    fieldnames = list(rows[0].keys()) + ["variant_change", "variant_note"]
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        for row in rows:
            output = dict(row)
            number = event_number(row["event_id"])
            if number in STRICT_CANDIDATES:
                output["intent_types"] = UNSPECIFIED
                output["variant_change"] = "stand_to_unspecified"
                output["variant_note"] = STRICT_CANDIDATES[number]["basis"]
            else:
                output["variant_change"] = ""
                output["variant_note"] = ""
            writer.writerow(output)


def main() -> int:
    rows, labels = load_labels()
    predictions = load_predictions()
    baseline = evaluate(labels, predictions)

    # The reconstruction must reproduce the published baseline exactly.
    published = json.loads(EVAL.read_text(encoding="utf-8"))["overall"]
    if baseline["overall"] != {
        "tp": published["tp"],
        "fp": published["fp"],
        "fn": published["fn"],
        "precision": published["precision"],
        "recall": published["recall"],
    }:
        raise RuntimeError(f"基线未复现：{baseline['overall']} vs {published}")

    strict = evaluate(variant_windows(labels, set(STRICT_CANDIDATES)), predictions)
    broad = evaluate(
        variant_windows(labels, set(STRICT_CANDIDATES) | set(SIBLING_CANDIDATES)),
        predictions,
    )
    deleted = evaluate(
        [
            item
            for item in labels
            if not (
                event_number(item.event_id) in STRICT_CANDIDATES
                and item.intent_type == STAND
            )
        ],
        predictions,
    )

    baseline_matches = {
        (item["label_event_id"], item["prediction_event_id"]) for item in baseline["matches"]
    }
    strict_matches = {
        (item["label_event_id"], item["prediction_event_id"]) for item in strict["matches"]
    }
    result = {
        "source_labels": str(LABELS.relative_to(ROOT)),
        "source_eval": str(EVAL.relative_to(ROOT)),
        "reconstruction": {
            "predictions": len(predictions),
            "baseline_reproduced": True,
        },
        "strict_rule": {
            "definition": "stand + no name in evidence_text + named student in immediately preceding event/lead-in",
            "changed_events": sort_events(STRICT_CANDIDATES),
            "baseline": baseline["overall"],
            "variant": strict["overall"],
            "by_intent_type": strict["by_intent_type"],
            "match_status_changes": {
                "dropped_matches": sorted(
                    f"{label}->{prediction}"
                    for label, prediction in baseline_matches - strict_matches
                ),
                "added_matches": sorted(
                    f"{label}->{prediction}"
                    for label, prediction in strict_matches - baseline_matches
                ),
            },
        },
        "sibling_no_name_rule": {
            "definition": "strict plus stand events with no name anywhere and single-student inference",
            "changed_events": sort_events({**STRICT_CANDIDATES, **SIBLING_CANDIDATES}),
            "variant": broad["overall"],
            "by_intent_type": broad["by_intent_type"],
        },
        "delete_instead_of_downgrade": {
            "changed_events": sort_events(STRICT_CANDIDATES),
            "variant": deleted["overall"],
        },
    }
    (OUT / "metrics.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    write_candidates(rows)
    write_variant(rows)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


def sort_events(items: dict[str, dict[str, str]]) -> list[str]:
    return sorted(items)


if __name__ == "__main__":
    raise SystemExit(main())
