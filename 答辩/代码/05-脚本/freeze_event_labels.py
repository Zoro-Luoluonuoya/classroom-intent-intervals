#!/usr/bin/env python3
"""把人工填写完的事件复核表冻结为事件级标注 CSV。

输入是 ``prepare_event_review_sheet.py`` 生成的 review.csv；输出只包含
``evaluate_events.py`` 需要的事件级字段，不包含 segment_id / human_is_event，
避免被误当成片段级标签。

规则：
    - 每一行都必须填写 human_is_event=0/1；
    - 判 1 时必须填写 human_intent_types 和 true_end_ms；
    - human_start_ms 可选；为空时用候选 start_ms，填了则用人工起点（可早于或晚于候选）；
    - human_split_points_ms 可选；分号分隔切点，用于把一条候选拆成多条事件；
    - human_split_types 可选；用 || 分隔各段类型，段内用分号分隔多标签；
    - 判 0 时不产生标注行；
    - 输出按 course_id/start_ms 排序，event_id 稳定生成。

用法：
    python3 scripts/freeze_event_labels.py \
        --review data/parallel/event_label_review_017/review.csv \
        --out data/labels/017_events_frozen.csv
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from classroom_intent.models import CLOSE_REASON_TO_STATUS, INTENT_TYPES  # noqa: E402


SCHEMA = "event-label-frozen/v1"
OUTPUT_COLUMNS = (
    "event_id",
    "course_id",
    "intent_types",
    "start_ms",
    "end_ms",
    "evidence_text",
    "end_status",
    "source_candidate_id",
    "reviewed_by",
    "reviewed_at",
    "review_note",
)
ALLOWED_STATUSES = set(CLOSE_REASON_TO_STATUS.values()) | {"unknown"}


@dataclass(frozen=True)
class FrozenEvent:
    course_id: str
    intent_types: Tuple[str, ...]
    start_ms: int
    end_ms: int
    evidence_text: str
    end_status: str
    source_candidate_id: str
    reviewed_by: str
    reviewed_at: str
    review_note: str


def _parse_types(value: str, where: str) -> Tuple[str, ...]:
    raw = (value or "").replace("，", ";").replace(",", ";").replace("|", ";")
    types: List[str] = []
    for item in raw.split(";"):
        item = item.strip()
        if item and item not in types:
            types.append(item)
    if not types:
        raise ValueError(f"{where} 判为 1 但 human_intent_types 为空")
    unknown = [item for item in types if item not in INTENT_TYPES]
    if unknown:
        raise ValueError(f"{where} 含未知意图类型：{', '.join(unknown)}")
    return tuple(types)


def _int_value(value: str, name: str, where: str) -> int:
    raw = (value or "").strip()
    if not raw:
        raise ValueError(f"{where} 缺少 {name}")
    try:
        number = int(float(raw))
    except ValueError as exc:
        raise ValueError(f"{where} 的 {name} 不是整数：{raw!r}") from exc
    if number < 0:
        raise ValueError(f"{where} 的 {name} 不能为负数：{number}")
    return number


def _optional_int(value: str, name: str, where: str) -> Optional[int]:
    raw = (value or "").strip()
    if not raw:
        return None
    return _int_value(raw, name, where)


def _split_points(value: str, where: str) -> List[int]:
    raw = (value or "").replace("，", ";").replace(",", ";").replace("|", ";")
    points: List[int] = []
    for item in raw.split(";"):
        item = item.strip()
        if item:
            points.append(_int_value(item, "human_split_points_ms", where))
    return points


def _split_type_specs(value: str) -> List[str]:
    raw = (value or "").strip()
    if not raw:
        return []
    return [item.strip() for item in raw.split("||") if item.strip()]


def load_frozen_events(path: Path) -> Tuple[List[FrozenEvent], Dict[str, object]]:
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        fields = set(reader.fieldnames or ())
        required = {
            "candidate_id",
            "course_id",
            "intent_types",
            "start_ms",
            "end_ms",
            "evidence_text",
            "human_is_event",
            "human_intent_types",
            "true_end_ms",
            "human_end_status",
            "human_note",
            "reviewed_by",
            "reviewed_at",
        }
        missing = sorted(required - fields)
        if missing:
            raise ValueError(f"{path} 缺少字段：{', '.join(missing)}")
        rows = list(reader)

    if not rows:
        raise ValueError(f"{path} 没有复核行")

    unresolved = [
        (row.get("candidate_id") or f"第 {index} 行")
        for index, row in enumerate(rows, 2)
        if (row.get("human_is_event") or "").strip() not in ("0", "1")
    ]
    if unresolved:
        preview = ", ".join(unresolved[:10])
        raise ValueError(
            f"还有 {len(unresolved)} 行未填写 human_is_event：{preview}"
            + (" ..." if len(unresolved) > 10 else "")
        )

    events: List[FrozenEvent] = []
    rejected = 0
    split_candidates = 0
    split_events = 0
    for line_no, row in enumerate(rows, 2):
        where = f"{path.name} 第 {line_no} 行"
        decision = (row.get("human_is_event") or "").strip()
        if decision == "0":
            rejected += 1
            continue
        course_id = (row.get("course_id") or "").strip()
        if not course_id:
            raise ValueError(f"{where} 缺少 course_id")
        candidate_start_ms = _int_value(row.get("start_ms", ""), "start_ms", where)
        human_start_ms = _optional_int(row.get("human_start_ms", ""), "human_start_ms", where)
        start_ms = candidate_start_ms if human_start_ms is None else human_start_ms
        end_ms = _int_value(row.get("true_end_ms", ""), "true_end_ms", where)
        if end_ms < start_ms:
            raise ValueError(f"{where} 的 true_end_ms 早于事件起点（human_start_ms/start_ms）")
        split_points = _split_points(row.get("human_split_points_ms", ""), where)
        bounds = [start_ms, *split_points, end_ms]
        for left, right in zip(bounds, bounds[1:]):
            if left >= right:
                raise ValueError(
                    f"{where} 的 human_split_points_ms 必须严格递增并落在事件起点与 "
                    f"true_end_ms 之间：{[start_ms, *split_points, end_ms]}"
                )
        reviewed_by = (row.get("reviewed_by") or "").strip()
        if not reviewed_by:
            raise ValueError(f"{where} 判为 1 但 reviewed_by 为空")
        status = (row.get("human_end_status") or "").strip() or "unknown"
        if status not in ALLOWED_STATUSES:
            raise ValueError(
                f"{where} 的 human_end_status 非法：{status!r}；"
                f"允许 {sorted(ALLOWED_STATUSES)}"
            )
        intent_types_raw = (row.get("human_intent_types") or "").strip()
        split_type_specs = _split_type_specs(row.get("human_split_types", ""))
        intent_types = _parse_types(intent_types_raw, where) if intent_types_raw else ()
        if not intent_types and not split_type_specs:
            raise ValueError(f"{where} 判为 1 但 human_intent_types 为空")
        base_note = (row.get("human_note") or "").strip()
        parts = len(bounds) - 1
        if split_type_specs and len(split_type_specs) != parts:
            raise ValueError(
                f"{where} 的 human_split_types 段数 {len(split_type_specs)} "
                f"与拆分后的段数 {parts} 不一致"
            )
        if parts > 1:
            split_candidates += 1
            split_events += parts
        for part_index, (part_start, part_end) in enumerate(zip(bounds, bounds[1:]), 1):
            note = base_note
            if parts > 1:
                note = "; ".join(item for item in (note, f"split={part_index}/{parts}") if item)
            part_types = (
                _parse_types(split_type_specs[part_index - 1], f"{where} 第 {part_index} 段")
                if split_type_specs
                else intent_types
            )
            events.append(
                FrozenEvent(
                    course_id=course_id,
                    intent_types=part_types,
                    start_ms=part_start,
                    end_ms=part_end,
                    evidence_text=(row.get("evidence_text") or "").strip(),
                    end_status=status,
                    source_candidate_id=(row.get("candidate_id") or "").strip(),
                    reviewed_by=reviewed_by,
                    reviewed_at=(row.get("reviewed_at") or "").strip(),
                    review_note=note,
                )
            )

    events.sort(key=lambda item: (item.course_id, item.start_ms, item.end_ms))
    summary = {
        "schema": SCHEMA,
        "source": str(path),
        "reviewed_rows": len(rows),
        "positive_events": len(events),
        "negative_candidates": rejected,
        "split_candidates": split_candidates,
        "events_from_split_candidates": split_events,
        "by_intent_type": dict(
            Counter(intent for event in events for intent in event.intent_types)
        ),
        "by_course": dict(Counter(event.course_id for event in events)),
    }
    return events, summary


def write_outputs(events: Sequence[FrozenEvent], summary: Dict[str, object], out: Path, force: bool) -> None:
    summary_path = out.with_suffix(".summary.json")
    if not force and (out.exists() or summary_path.exists()):
        raise FileExistsError(f"{out} 或 {summary_path} 已存在；换路径或加 --force")
    out.parent.mkdir(parents=True, exist_ok=True)
    counters: Dict[str, int] = Counter()
    with out.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=OUTPUT_COLUMNS)
        writer.writeheader()
        for event in events:
            counters[event.course_id] += 1
            writer.writerow(
                {
                    "event_id": f"label:{event.course_id}:{counters[event.course_id]:04d}",
                    "course_id": event.course_id,
                    "intent_types": ";".join(event.intent_types),
                    "start_ms": event.start_ms,
                    "end_ms": event.end_ms,
                    "evidence_text": event.evidence_text,
                    "end_status": event.end_status,
                    "source_candidate_id": event.source_candidate_id,
                    "reviewed_by": event.reviewed_by,
                    "reviewed_at": event.reviewed_at,
                    "review_note": event.review_note,
                }
            )
    summary_path.write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--review", required=True, help="人工填写后的 review.csv")
    parser.add_argument("--out", required=True, help="事件级冻结 CSV 路径")
    parser.add_argument("--force", action="store_true", help="允许覆盖已有输出")
    args = parser.parse_args()
    try:
        events, summary = load_frozen_events(Path(args.review))
        write_outputs(events, summary, Path(args.out), args.force)
    except (ValueError, FileExistsError) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2
    print(
        f"已冻结 {summary['positive_events']} 个事件，"
        f"排除 {summary['negative_candidates']} 个候选：{args.out}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
