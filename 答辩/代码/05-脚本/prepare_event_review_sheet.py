#!/usr/bin/env python3
"""把事件级候选草稿整理成可人工填写的复核表。

输入是 ``build_event_label_draft.py`` 生成的候选 CSV（例如 threshold_0ms.csv），
输出：
    review.csv  预填候选信息，人工填写 human_is_event / true_end_ms 等列；
    review.md   按复核批次分组的可读清单。

本脚本不读取运行中的 data/runs/，不调用 ASR/NLP，也不把草稿当正式标签。

用法：
    python3 scripts/prepare_event_review_sheet.py \
        --candidates data/parallel/event_label_draft_017_v1/threshold_0ms.csv \
        --out-dir data/parallel/event_label_review_017
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Sequence


SCHEMA = "event-label-review-sheet/v1"
DRAFT_STATUS = "draft_candidate_not_ground_truth"

REVIEW_COLUMNS = (
    "review_batch",
    "review_priority",
    "candidate_id",
    "course_id",
    "intent_types",
    "start_ms",
    "end_ms",
    "duration_ms",
    "segment_count",
    "listen_start_s",
    "listen_end_s",
    "review_reasons",
    "evidence_text",
    "human_is_event",
    "human_intent_types",
    "human_start_ms",
    "true_end_ms",
    "human_split_points_ms",
    "human_split_types",
    "human_end_status",
    "human_note",
    "reviewed_by",
    "reviewed_at",
)

HIGH_PRIORITY_MARKERS = (
    "long_segment",
    "long_candidate",
    "mixed_student_response",
    "source_note_requires_review",
    "merged_across_gap",
)


@dataclass(frozen=True)
class Candidate:
    candidate_id: str
    course_id: str
    intent_types: str
    start_ms: int
    end_ms: int
    duration_ms: int
    segment_count: int
    review_reasons: str
    evidence_text: str
    priority: str

    @property
    def listen_start_s(self) -> float:
        return round(max(0.0, self.start_ms / 1000.0 - 2.0), 2)

    @property
    def listen_end_s(self) -> float:
        return round(self.end_ms / 1000.0 + 5.0, 2)

    def to_row(self, batch: int) -> Dict[str, object]:
        return {
            "review_batch": batch,
            "review_priority": self.priority,
            "candidate_id": self.candidate_id,
            "course_id": self.course_id,
            "intent_types": self.intent_types,
            "start_ms": self.start_ms,
            "end_ms": self.end_ms,
            "duration_ms": self.duration_ms,
            "segment_count": self.segment_count,
            "listen_start_s": self.listen_start_s,
            "listen_end_s": self.listen_end_s,
            "review_reasons": self.review_reasons,
            "evidence_text": self.evidence_text,
            "human_is_event": "",
            "human_intent_types": "",
            "human_start_ms": "",
            "true_end_ms": "",
            "human_split_points_ms": "",
            "human_split_types": "",
            "human_end_status": "",
            "human_note": "",
            "reviewed_by": "",
            "reviewed_at": "",
        }


def _int_field(row: Dict[str, str], name: str, where: str) -> int:
    raw = (row.get(name) or "").strip()
    if not raw:
        raise ValueError(f"{where} 缺少 {name}")
    try:
        value = int(float(raw))
    except ValueError as exc:
        raise ValueError(f"{where} 的 {name} 不是整数：{raw!r}") from exc
    if value < 0:
        raise ValueError(f"{where} 的 {name} 不能为负数：{value}")
    return value


def load_candidates(path: Path) -> List[Candidate]:
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        fields = set(reader.fieldnames or ())
        required = {
            "candidate_id",
            "course_id",
            "intent_types",
            "start_ms",
            "end_ms",
            "segment_count",
            "review_reasons",
            "evidence_text",
        }
        missing = sorted(required - fields)
        if missing:
            raise ValueError(f"{path} 缺少字段：{', '.join(missing)}")
        candidates: List[Candidate] = []
        seen = set()
        for line_no, row in enumerate(reader, 2):
            where = f"{path.name} 第 {line_no} 行"
            candidate_id = (row.get("candidate_id") or "").strip()
            if not candidate_id:
                raise ValueError(f"{where} 缺少 candidate_id")
            if candidate_id in seen:
                raise ValueError(f"{where} 的 candidate_id 重复：{candidate_id}")
            seen.add(candidate_id)
            status = (row.get("label_status") or "").strip()
            if status and status != DRAFT_STATUS:
                raise ValueError(f"{where} 不是候选草稿：label_status={status!r}")
            start_ms = _int_field(row, "start_ms", where)
            end_ms = _int_field(row, "end_ms", where)
            if end_ms < start_ms:
                raise ValueError(f"{where} 的 end_ms 早于 start_ms")
            reasons = (row.get("review_reasons") or "").strip()
            priority = (
                "high"
                if any(marker in reasons for marker in HIGH_PRIORITY_MARKERS)
                else "normal"
            )
            candidates.append(
                Candidate(
                    candidate_id=candidate_id,
                    course_id=(row.get("course_id") or "").strip(),
                    intent_types=(row.get("intent_types") or "").strip(),
                    start_ms=start_ms,
                    end_ms=end_ms,
                    duration_ms=end_ms - start_ms,
                    segment_count=_int_field(row, "segment_count", where),
                    review_reasons=reasons,
                    evidence_text=(row.get("evidence_text") or "").strip(),
                    priority=priority,
                )
            )
    if not candidates:
        raise ValueError(f"{path} 没有候选行")
    candidates.sort(key=lambda item: (item.course_id, item.start_ms, item.end_ms, item.candidate_id))
    return candidates


def assign_batches(candidates: Sequence[Candidate], batch_count: int = 4) -> List[int]:
    if batch_count <= 0:
        raise ValueError("batch_count 必须为正数")
    total = len(candidates)
    effective = min(batch_count, total)
    return [
        min(effective, (index * effective) // total + 1)
        for index in range(total)
    ]


def _md_escape(value: str) -> str:
    return value.replace("|", "\\|").replace("\n", " ")


def _short(value: str, limit: int = 180) -> str:
    value = " ".join(value.split())
    return value if len(value) <= limit else value[: limit - 1] + "…"


def render_markdown(candidates: Sequence[Candidate], batches: Sequence[int], source: Path) -> str:
    high = sum(1 for item in candidates if item.priority == "high")
    multi = sum(1 for item in candidates if item.segment_count > 1)
    lines = [
        "# 事件级候选人工复核表",
        "",
        f"来源：`{source}`",
        "",
        "状态：**草稿候选，不是正式事件级真值**。所有行都必须人工判定；"
        "`end_ms` 只是候选分组内最后一个 ASR 片段的终点，不是学生应答结束时间。",
        "",
        "## 汇总",
        "",
        f"- 候选事件：{len(candidates)}",
        f"- 多片段候选：{multi}",
        f"- 高优先级复核：{high}",
        f"- 复核批次：{max(batches) if batches else 0}",
        "",
        "## 填写方式",
        "",
        "1. 打开同目录 `review.csv`；",
        "2. 每行填写 `human_is_event`：`1` 表示计入目标互动，`0` 表示不计入；",
        "3. 判 `1` 时必填 `human_intent_types`（`invite_hand_raise`、"
        "`invite_stand_answer`、`invite_answer_unspecified` 之一或分号分隔多标签）"
        "和 `true_end_ms`（回听后学生应答结束的毫秒时间）；",
        "4. `human_start_ms` 可选：人工修正事件起点，留空则用候选 `start_ms`；",
        "5. `human_split_points_ms` 可选：分号分隔切点，用于把一条候选拆成多条事件；",
        "6. `human_split_types` 可选：拆分后各段类型不同时填写，用 `||` 分隔；",
        "7. 判 `0` 时其余判定列可留空，建议在 `human_note` 写不计入原因；"
        "若只是并入其他事件，写 `subsumed_by=编号`；",
        "8. 全部行都有判定后运行 `scripts/freeze_event_labels.py`。",
        "",
        "`listen_start_s` / `listen_end_s` 是建议试听窗口（候选前 2 秒到候选后 5 秒），"
        "可用现有 `data/017_timeline_player.html` 或任意播放器定位。",
        "",
    ]
    for batch in sorted(set(batches)):
        rows = [
            (candidate, batch_no)
            for candidate, batch_no in zip(candidates, batches)
            if batch_no == batch
        ]
        lines.extend(
            [
                f"## 批次 {batch}（{len(rows)} 条）",
                "",
                "| # | 优先级 | 时间 | 候选区间 | 片段 | 标记 | 原文（截断） |",
                "| ---: | --- | ---: | --- | ---: | --- | --- |",
            ]
        )
        for number, (candidate, _batch_no) in enumerate(rows, 1):
            start_s = candidate.start_ms / 1000.0
            end_s = candidate.end_ms / 1000.0
            lines.append(
                "| {number} | {priority} | {start:.1f}s | {start_ms}–{end_ms} ms | "
                "{segments} | {reasons} | {text} |".format(
                    number=number,
                    priority="高" if candidate.priority == "high" else "普通",
                    start=start_s,
                    start_ms=candidate.start_ms,
                    end_ms=candidate.end_ms,
                    segments=candidate.segment_count,
                    reasons=_md_escape(candidate.review_reasons or "-"),
                    text=_md_escape(_short(candidate.evidence_text)),
                )
            )
        lines.append("")
    return "\n".join(lines) + "\n"


def write_outputs(candidates: Sequence[Candidate], source: Path, out_dir: Path, force: bool) -> None:
    review_csv = out_dir / "review.csv"
    review_md = out_dir / "review.md"
    if not force and (review_csv.exists() or review_md.exists()):
        raise FileExistsError(
            f"{out_dir} 已有复核产物；换一个新目录或显式加 --force 覆盖"
        )
    out_dir.mkdir(parents=True, exist_ok=True)
    batches = assign_batches(candidates)
    with review_csv.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=REVIEW_COLUMNS)
        writer.writeheader()
        for candidate, batch in zip(candidates, batches):
            writer.writerow(candidate.to_row(batch))
    review_md.write_text(render_markdown(candidates, batches, source), encoding="utf-8")
    summary = {
        "schema": SCHEMA,
        "source": str(source),
        "candidate_count": len(candidates),
        "high_priority_count": sum(1 for item in candidates if item.priority == "high"),
        "multi_segment_count": sum(1 for item in candidates if item.segment_count > 1),
        "batch_count": max(batches) if batches else 0,
        "review_status": "pending",
    }
    (out_dir / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--candidates", required=True, help="候选事件 CSV")
    parser.add_argument("--out-dir", required=True, help="复核产物目录")
    parser.add_argument("--force", action="store_true", help="允许覆盖已有产物")
    args = parser.parse_args()
    source = Path(args.candidates)
    try:
        candidates = load_candidates(source)
        write_outputs(candidates, source, Path(args.out_dir), args.force)
    except (ValueError, FileExistsError) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2
    print(f"已生成 {len(candidates)} 条复核记录：{args.out_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
