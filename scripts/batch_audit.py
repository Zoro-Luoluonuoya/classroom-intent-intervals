#!/usr/bin/env python3
"""只读审计一个批处理目录的完整运行状态。

只读以下文件，不创建/修改任何文件：
    <run-root>/batch_plan.json
    <run-root>/<course_id>/manifest.json
    <run-root>/<course_id>/checkpoint.json
    <run-root>/<course_id>/errors.jsonl

状态口径：
    completed / failed / partial / running：直接取 manifest.status；
    missing：batch_plan 中期望的课程没有可读 manifest；
    running 的尾部进度取 checkpoint.last_processed_audio_ms，因为运行中的
    manifest 是启动快照，last_processed_audio_ms 可能仍为 0。

用法：
    python3 scripts/batch_audit.py --run-root data/runs/s3_day_001_016_1x_20261111
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional


TERMINAL_STATUSES = {"completed", "failed", "partial"}
KNOWN_STATUSES = TERMINAL_STATUSES | {"running", "skipped"}


@dataclass
class CourseAudit:
    seq: str
    course_id: str
    status: str
    event_count: int
    tail_ms: int
    error: str
    warnings: List[str]


def _json(path: Path) -> Optional[dict]:
    if not path.exists():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return payload if isinstance(payload, dict) else None


def _int(value: object, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _last_error(path: Path) -> str:
    if not path.exists():
        return ""
    last = ""
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                last = line.strip()
    except OSError:
        return ""
    if not last:
        return ""
    try:
        payload = json.loads(last)
        if isinstance(payload, dict):
            return str(payload.get("error") or payload.get("message") or last)
    except json.JSONDecodeError:
        pass
    return last


def _expected_courses(run_root: Path) -> List[dict]:
    plan = _json(run_root / "batch_plan.json") or {}
    courses = plan.get("courses")
    if isinstance(courses, list) and courses:
        result = []
        for item in courses:
            if not isinstance(item, dict) or not item.get("course_id"):
                continue
            result.append(
                {
                    "course_id": str(item["course_id"]),
                    "seq": str(item.get("seq") or ""),
                    "audio_duration_ms": _int(item.get("audio_duration_ms"), 0),
                    "audio_path": str(item.get("audio_path") or ""),
                }
            )
        return result
    result = []
    if run_root.exists():
        for child in sorted(run_root.iterdir()):
            if not child.is_dir() or child.name.startswith("_"):
                continue
            manifest = _json(child / "manifest.json") or {}
            course_id = str(manifest.get("course_id") or child.name)
            result.append(
                {
                    "course_id": course_id,
                    "seq": str(manifest.get("seq") or ""),
                    "audio_duration_ms": _int(manifest.get("audio_duration_ms"), 0),
                    "audio_path": str(manifest.get("source_path") or ""),
                }
            )
    return result


def audit_course(run_root: Path, expected: dict) -> CourseAudit:
    course_id = expected["course_id"]
    seq = expected["seq"]
    course_dir = run_root / course_id
    manifest_path = course_dir / "manifest.json"
    manifest = _json(manifest_path)
    if manifest is None:
        tail = _int(expected.get("audio_duration_ms"), 0)
        audio_path = str(expected.get("audio_path") or "")
        if audio_path and Path(audio_path).exists():
            error = "manifest 未生成（音频存在，可能尚未开始）"
        elif audio_path:
            error = f"音频缺失：{audio_path}"
        else:
            error = "manifest 缺失或不可解析"
        return CourseAudit(
            seq=seq,
            course_id=course_id,
            status="missing",
            event_count=0,
            tail_ms=tail,
            error=error,
            warnings=[],
        )

    status = str(manifest.get("status") or "unknown")
    warnings: List[str] = []
    if status not in KNOWN_STATUSES:
        warnings.append(f"未知 manifest.status={status!r}")

    duration = _int(manifest.get("audio_duration_ms"), 0) or _int(
        expected.get("audio_duration_ms"), 0
    )
    last_processed = _int(manifest.get("last_processed_audio_ms"), 0)
    tail = manifest.get("tail_unprocessed_ms")
    tail_ms = _int(tail, max(0, duration - last_processed))

    checkpoint = _json(course_dir / "checkpoint.json")
    if status == "running":
        if checkpoint is None:
            warnings.append("running 无 checkpoint，尾部按启动快照计算")
        else:
            cp_last = _int(checkpoint.get("last_processed_audio_ms"), 0)
            if cp_last > last_processed:
                last_processed = cp_last
                tail_ms = max(0, duration - last_processed)
                warnings.append("running 尾部取 checkpoint 进度")
            elif cp_last == 0 and duration > 0:
                warnings.append("running checkpoint 进度为 0")
            cp_status = str(checkpoint.get("status") or "")
            if cp_status and cp_status != status:
                warnings.append(f"checkpoint.status={cp_status} 与 manifest.status 不一致")

    if status == "completed":
        if tail_ms != 0:
            warnings.append(f"completed 但 tail_unprocessed_ms={tail_ms}")
        if not manifest.get("ended_at"):
            warnings.append("completed 但 ended_at 为空")
        if manifest.get("error"):
            warnings.append("completed 但 error 非空")
    elif status == "failed":
        if not manifest.get("error"):
            warnings.append("failed 但 error 为空")
    elif status == "partial":
        if not manifest.get("interruption_reason"):
            warnings.append("partial 但 interruption_reason 为空")
    elif status == "running":
        if manifest.get("ended_at"):
            warnings.append("running 但 ended_at 非空")
    elif status == "skipped":
        warnings.append("skipped 不是终端运行结果，需确认续跑策略")

    error = str(manifest.get("error") or manifest.get("interruption_reason") or "").strip()
    if not error:
        error = _last_error(course_dir / "errors.jsonl")
    if len(error) > 120:
        error = error[:119] + "…"
    if not error:
        error = "-"

    return CourseAudit(
        seq=seq,
        course_id=course_id,
        status=status,
        event_count=_int(manifest.get("event_count"), 0),
        tail_ms=tail_ms,
        error=error,
        warnings=warnings,
    )


def _label(item: CourseAudit) -> str:
    if item.seq and item.course_id:
        return f"{item.seq}/{item.course_id[:10]}"
    return item.course_id[:14]


def render(audits: List[CourseAudit]) -> str:
    headers = ("课程", "状态", "事件数", "尾部 ms", "错误摘要")
    rows = [
        (_label(item), item.status, str(item.event_count), str(item.tail_ms), item.error)
        for item in audits
    ]
    widths = [len(header) for header in headers]
    for row in rows:
        for index, value in enumerate(row):
            widths[index] = max(widths[index], len(value))
    lines = [
        "  ".join(header.ljust(widths[index]) for index, header in enumerate(headers)),
        "  ".join("-" * width for width in widths),
    ]
    for row in rows:
        lines.append(
            "  ".join(value.ljust(widths[index]) for index, value in enumerate(row))
        )
    counts = Counter(item.status for item in audits)
    warnings = sum(len(item.warnings) for item in audits)
    status_text = " ".join(
        f"{status}={counts.get(status, 0)}"
        for status in ("completed", "running", "partial", "failed", "missing", "skipped")
        if counts.get(status)
    )
    total_tail = sum(item.tail_ms for item in audits)
    started_tail = sum(item.tail_ms for item in audits if item.status != "missing")
    missing_tail = sum(item.tail_ms for item in audits if item.status == "missing")
    total_events = sum(item.event_count for item in audits)
    lines.append("")
    lines.append(
        f"总计: 课程={len(audits)} {status_text}; 事件={total_events}; "
        f"尾部未处理={total_tail}ms"
        f"（已启动={started_tail}ms，未开始/缺失={missing_tail}ms）; "
        f"审计告警={warnings}"
    )
    for item in audits:
        for warning in item.warnings:
            lines.append(f"  告警 {_label(item)}: {warning}")
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-root", required=True, help="批处理运行根目录（只读）")
    parser.add_argument(
        "--fail-on-issues",
        action="store_true",
        help="存在 failed/partial/missing 或审计告警时返回非零退出码",
    )
    args = parser.parse_args()
    run_root = Path(args.run_root)
    if not run_root.exists():
        print(f"错误：目录不存在：{run_root}", file=sys.stderr)
        return 2
    expected = _expected_courses(run_root)
    if not expected:
        print(f"错误：{run_root} 没有 batch_plan.json 或课程目录", file=sys.stderr)
        return 2
    audits = [audit_course(run_root, item) for item in expected]
    print(render(audits))
    issues = any(
        item.status in {"failed", "partial", "missing", "skipped"} or item.warnings
        for item in audits
    )
    return 1 if args.fail_on_issues and issues else 0


if __name__ == "__main__":
    raise SystemExit(main())
