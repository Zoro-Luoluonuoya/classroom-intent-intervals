#!/usr/bin/env python3
"""从冻结的片段级人工标注生成事件级候选草稿（不生成正式标签）。

分组规则：同一课程内按时间排序；若下一片段 start_ms 减去当前分组 end_ms
不大于阈值，则并入同一候选事件。阈值只用于暴露不同合并假设，不代表人工
确认过的事件边界。

用法：
    python3 scripts/build_event_label_draft.py \
        --labels data/labels/017_0-600s_frozen.csv \
                 data/labels/017_600-1200s_frozen.csv \
        --thresholds-ms 0,1000,4000,8000 \
        --out-dir data/parallel/event_label_draft_017_v1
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


SCHEMA = "event-label-candidate-draft/v1"
LABEL_STATUS = "draft_candidate_not_ground_truth"
DEFAULT_THRESHOLDS_MS = (0, 1000, 4000, 8000)
LONG_SEGMENT_MS = 20_000
LONG_CANDIDATE_MS = 30_000
STUDENT_RESPONSE_MARKERS = (
    "不对不对",
    "可以可以",
    "没没有",
    "有有有",
    "是的，",
    "嗯，我觉得",
    "我觉得就是",
)
REVIEW_NOTE_MARKERS = ("复核", "暂记", "质疑")

OUTPUT_COLUMNS = (
    "course_id",
    "intent_types",
    "start_ms",
    "end_ms",
    "segment_ids",
    "evidence_text",
    "needs_review",
    "review_reasons",
    "candidate_id",
    "label_status",
    "segment_count",
    "duration_ms",
    "source_files",
)


@dataclass(frozen=True)
class PositiveSegment:
    segment_id: str
    course_id: str
    start_ms: int
    end_ms: int
    text: str
    intent_types: Tuple[str, ...]
    note: str
    proposal_note: str
    source_file: str


@dataclass(frozen=True)
class CandidateGroup:
    course_id: str
    threshold_ms: int
    start_ms: int
    end_ms: int
    segments: Tuple[PositiveSegment, ...]
    intent_types: Tuple[str, ...]
    review_reasons: Tuple[str, ...]

    @property
    def candidate_id(self) -> str:
        first = self.segments[0].segment_id.rsplit(":", 1)[-1]
        last = self.segments[-1].segment_id.rsplit(":", 1)[-1]
        return f"draft:{self.course_id}:t{self.threshold_ms}:{first}-{last}"


def parse_thresholds(value: str) -> Tuple[int, ...]:
    thresholds: List[int] = []
    for item in (value or "").split(","):
        item = item.strip()
        if not item:
            continue
        threshold = int(item)
        if threshold < 0:
            raise ValueError(f"分组阈值不能为负数：{threshold}")
        if threshold not in thresholds:
            thresholds.append(threshold)
    if not thresholds:
        raise ValueError("至少需要一个非负分组阈值")
    return tuple(thresholds)


def parse_types(value: str) -> Tuple[str, ...]:
    normalized = (value or "").replace("，", ";").replace(",", ";").replace("|", ";")
    return tuple(sorted({item.strip() for item in normalized.split(";") if item.strip()}))


def _course_id_from_segment(segment_id: str, where: str) -> str:
    course_id = segment_id.split(":", 1)[0].strip()
    if not course_id:
        raise ValueError(f"{where} 的 segment_id 缺少 course_id：{segment_id!r}")
    return course_id


def _int_value(row: Dict[str, str], name: str, where: str) -> int:
    raw = (row.get(name) or "").strip()
    if not raw:
        raise ValueError(f"{where} 缺少 {name}")
    try:
        return int(raw)
    except ValueError as exc:
        raise ValueError(f"{where} 的 {name} 不是整数：{raw!r}") from exc


def load_positive_segments(
    paths: Sequence[Path],
) -> Tuple[List[PositiveSegment], List[str], int]:
    """读取冻结片段标注，只保留 human_is_event=1 的行。"""

    segments: List[PositiveSegment] = []
    warnings: List[str] = []
    source_rows = 0
    seen: Dict[str, PositiveSegment] = {}
    for path in paths:
        with path.open("r", encoding="utf-8-sig", newline="") as handle:
            reader = csv.DictReader(handle)
            fields = set(reader.fieldnames or ())
            required = {"segment_id", "start_ms", "end_ms", "text", "human_is_event"}
            missing = sorted(required - fields)
            if missing:
                raise ValueError(f"{path} 缺少字段：{', '.join(missing)}")
            for line_no, row in enumerate(reader, 2):
                source_rows += 1
                where = f"{path.name} 第 {line_no} 行"
                human_is_event = (row.get("human_is_event") or "").strip()
                if human_is_event not in ("0", "1"):
                    raise ValueError(f"{where} 的 human_is_event 未冻结：{human_is_event!r}")
                if human_is_event != "1":
                    continue

                segment_id = (row.get("segment_id") or "").strip()
                if not segment_id:
                    raise ValueError(f"{where} 缺少 segment_id")
                start_ms = _int_value(row, "start_ms", where)
                end_ms = _int_value(row, "end_ms", where)
                if start_ms > end_ms:
                    raise ValueError(f"{where} 的 start_ms 大于 end_ms")
                segment = PositiveSegment(
                    segment_id=segment_id,
                    course_id=_course_id_from_segment(segment_id, where),
                    start_ms=start_ms,
                    end_ms=end_ms,
                    text=(row.get("text") or "").strip(),
                    intent_types=parse_types(row.get("human_intent_types", "")),
                    note=(row.get("note") or "").strip(),
                    proposal_note=(row.get("proposal_note") or "").strip(),
                    source_file=str(path),
                )
                previous = seen.get(segment_id)
                if previous is not None:
                    if previous != segment:
                        raise ValueError(f"同一 segment_id 在输入中出现冲突：{segment_id}")
                    warnings.append(f"重复正例片段已去重：{segment_id}")
                    continue
                seen[segment_id] = segment
                segments.append(segment)

    segments.sort(key=lambda item: (item.course_id, item.start_ms, item.end_ms, item.segment_id))
    return segments, warnings, source_rows


def _review_reasons(group: Sequence[PositiveSegment], threshold_ms: int) -> Tuple[str, ...]:
    reasons = {"candidate_boundary_unconfirmed"}
    for index, segment in enumerate(group):
        duration_ms = segment.end_ms - segment.start_ms
        if duration_ms > LONG_SEGMENT_MS:
            reasons.add(f"long_segment:{segment.segment_id.rsplit(':', 1)[-1]}={duration_ms}ms")

        note = f"{segment.note} {segment.proposal_note}"
        if any(marker in note for marker in REVIEW_NOTE_MARKERS):
            reasons.add(f"source_note_requires_review:{segment.segment_id.rsplit(':', 1)[-1]}")
        if "学生回答" in note or "混入" in note:
            reasons.add(f"mixed_student_response_from_note:{segment.segment_id.rsplit(':', 1)[-1]}")

        marker = next((item for item in STUDENT_RESPONSE_MARKERS if item in segment.text), None)
        if marker:
            reasons.add(
                f"mixed_student_response_suspected:{segment.segment_id.rsplit(':', 1)[-1]}={marker}"
            )

        if not segment.intent_types:
            reasons.add(f"missing_intent_types:{segment.segment_id.rsplit(':', 1)[-1]}")

        if index:
            gap_ms = segment.start_ms - group[index - 1].end_ms
            if gap_ms > 0:
                reasons.add(
                    f"merged_across_gap:{group[index - 1].segment_id.rsplit(':', 1)[-1]}->"
                    f"{segment.segment_id.rsplit(':', 1)[-1]}={gap_ms}ms"
                )

    duration_ms = max(item.end_ms for item in group) - min(item.start_ms for item in group)
    if duration_ms > LONG_CANDIDATE_MS:
        reasons.add(f"long_candidate={duration_ms}ms")
    return tuple(sorted(reasons))


def build_candidates(
    segments: Iterable[PositiveSegment], threshold_ms: int
) -> List[CandidateGroup]:
    """按课程和阈值生成候选事件；相邻间隔等于阈值时合并。"""

    if threshold_ms < 0:
        raise ValueError(f"分组阈值不能为负数：{threshold_ms}")
    ordered = sorted(
        segments, key=lambda item: (item.course_id, item.start_ms, item.end_ms, item.segment_id)
    )
    groups: List[CandidateGroup] = []
    current: List[PositiveSegment] = []
    current_course: Optional[str] = None
    current_end = 0

    def flush() -> None:
        if not current:
            return
        intent_types = tuple(sorted({item for segment in current for item in segment.intent_types}))
        groups.append(
            CandidateGroup(
                course_id=current[0].course_id,
                threshold_ms=threshold_ms,
                start_ms=min(item.start_ms for item in current),
                end_ms=max(item.end_ms for item in current),
                segments=tuple(current),
                intent_types=intent_types,
                review_reasons=_review_reasons(current, threshold_ms),
            )
        )

    for segment in ordered:
        if not current:
            current = [segment]
            current_course = segment.course_id
            current_end = segment.end_ms
            continue
        gap_ms = segment.start_ms - current_end
        if segment.course_id == current_course and gap_ms <= threshold_ms:
            current.append(segment)
            current_end = max(current_end, segment.end_ms)
            continue
        flush()
        current = [segment]
        current_course = segment.course_id
        current_end = segment.end_ms
    flush()
    return groups


def candidate_row(group: CandidateGroup) -> Dict[str, object]:
    return {
        "course_id": group.course_id,
        "intent_types": ";".join(group.intent_types),
        "start_ms": group.start_ms,
        "end_ms": group.end_ms,
        "segment_ids": ";".join(item.segment_id for item in group.segments),
        "evidence_text": " || ".join(item.text for item in group.segments if item.text),
        "needs_review": 1,
        "review_reasons": ";".join(group.review_reasons),
        "candidate_id": group.candidate_id,
        "label_status": LABEL_STATUS,
        "segment_count": len(group.segments),
        "duration_ms": group.end_ms - group.start_ms,
        "source_files": ";".join(sorted({item.source_file for item in group.segments})),
    }


def build_summary(
    segments: Sequence[PositiveSegment],
    groups_by_threshold: Dict[int, Sequence[CandidateGroup]],
    source_files: Sequence[Path],
    source_rows: int,
    warnings: Sequence[str],
) -> Dict[str, object]:
    threshold_summaries: Dict[str, object] = {}
    for threshold_ms, groups in groups_by_threshold.items():
        reason_counts = Counter(reason for group in groups for reason in group.review_reasons)
        course_counts = Counter(group.course_id for group in groups)
        threshold_summaries[str(threshold_ms)] = {
            "candidate_count": len(groups),
            "candidate_counts_by_course": dict(sorted(course_counts.items())),
            "multi_segment_group_count": sum(1 for group in groups if len(group.segments) > 1),
            "multi_intent_group_count": sum(1 for group in groups if len(group.intent_types) > 1),
            "review_required_count": sum(1 for group in groups if group.review_reasons),
            "review_reason_counts": dict(sorted(reason_counts.items())),
        }

    intent_counts = Counter(item for segment in segments for item in segment.intent_types)
    return {
        "schema": SCHEMA,
        "draft_only": True,
        "label_status": LABEL_STATUS,
        "notice": "候选事件草稿只用于人工复核，不是事件级人工标签，不得直接作为验收真值。",
        "grouping_rule": "同一课程内，下一片段 start_ms - 当前分组 end_ms <= 阈值时合并",
        "source_files": [str(path) for path in source_files],
        "source_rows": source_rows,
        "positive_segments": len(segments),
        "course_ids": sorted({segment.course_id for segment in segments}),
        "intent_type_segment_counts": dict(sorted(intent_counts.items())),
        "thresholds_ms": list(groups_by_threshold),
        "thresholds": threshold_summaries,
        "warnings": list(warnings),
    }


def write_draft_outputs(
    out_dir: Path,
    groups_by_threshold: Dict[int, Sequence[CandidateGroup]],
    summary: Dict[str, object],
) -> List[Path]:
    """写入全新的输出目录；任何已有目录/文件都拒绝覆盖。"""

    if out_dir.exists():
        raise FileExistsError(f"输出目录已存在，拒绝覆盖：{out_dir}")
    out_dir.mkdir(parents=True, exist_ok=False)
    written: List[Path] = []
    for threshold_ms, groups in groups_by_threshold.items():
        path = out_dir / f"threshold_{threshold_ms}ms.csv"
        with path.open("x", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=OUTPUT_COLUMNS)
            writer.writeheader()
            for group in groups:
                writer.writerow(candidate_row(group))
        written.append(path)

    summary_path = out_dir / "summary.json"
    with summary_path.open("x", encoding="utf-8") as handle:
        json.dump(summary, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
    written.append(summary_path)
    return written


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="从片段级冻结标注生成事件级候选草稿")
    parser.add_argument(
        "--labels",
        nargs="+",
        default=[
            "data/labels/017_0-600s_frozen.csv",
            "data/labels/017_600-1200s_frozen.csv",
        ],
        help="片段级冻结标注 CSV；默认使用课程 017 的两份冻结文件",
    )
    parser.add_argument("--thresholds-ms", default="0,1000,4000,8000")
    parser.add_argument("--out-dir", required=True, help="必须是不存在的新目录")
    args = parser.parse_args(argv)

    try:
        thresholds = parse_thresholds(args.thresholds_ms)
        source_files = [Path(item) for item in args.labels]
        segments, warnings, source_rows = load_positive_segments(source_files)
        groups_by_threshold = {
            threshold: build_candidates(segments, threshold) for threshold in thresholds
        }
        summary = build_summary(
            segments, groups_by_threshold, source_files, source_rows, warnings
        )
        written = write_draft_outputs(Path(args.out_dir), groups_by_threshold, summary)
    except (OSError, ValueError) as exc:
        print(f"[event-label-draft] 失败：{exc}", file=sys.stderr)
        return 2

    counts = ", ".join(
        f"{threshold}ms={len(groups)}" for threshold, groups in groups_by_threshold.items()
    )
    print(f"[event-label-draft] 正例片段={len(segments)}；候选事件：{counts}")
    for path in written:
        print(f"[event-label-draft] 写入 {path}")
    print("[event-label-draft] 全部为待人工复核草稿，不是正式事件标签。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
