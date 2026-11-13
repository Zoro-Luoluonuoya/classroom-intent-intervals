#!/usr/bin/env python3
"""汇总一个批处理目录里的事件总延迟，输出 P50/P95/max 与完整性提示。

验收口径是事件级 ``total_latency = t_first_output - t_evidence_end``，对应
``manifest.event_timings[].latency_ms``。本脚本只读 manifest 和 events.jsonl，
不重跑 ASR/NLP。manifest 可能保留后来被撤回/合并的候选事件 timing，因此同时
报告“全部 timing”和“最终事件”两套统计；验收优先使用最终事件。

用法：
    python3 scripts/latency_summary.py --run-root data/runs/s3_full_017
    python3 scripts/latency_summary.py --run-root data/runs/full_17 --out data/qc/latency.json
"""

from __future__ import annotations

import argparse
import json
import math
import statistics
import sys
from pathlib import Path
from typing import Dict, List, Optional, Sequence


TARGET_P95_MS = 30000
MIN_EVENTS_FOR_P95 = 20


def percentile(values: Sequence[int], q: float) -> Optional[float]:
    if not values:
        return None
    ordered = sorted(values)
    rank = max(1, int(math.ceil(q * len(ordered))))
    return float(ordered[rank - 1])


def _event_latency(item: Dict[str, object]) -> Optional[int]:
    value = item.get("latency_ms")
    if value is not None:
        return max(0, int(value))
    end_ms = item.get("evidence_end_ms")
    output_ms = item.get("output_wall_ms")
    if end_ms is not None and output_ms is not None:
        return max(0, int(output_ms) - int(end_ms))
    return None


def _load_final_event_ids(path: Path) -> Optional[set]:
    """读取最终 events.jsonl；文件不存在或损坏时返回 None。"""
    events_path = path.parent / "events.jsonl"
    if not events_path.exists():
        return None
    try:
        event_ids = set()
        with events_path.open("r", encoding="utf-8") as handle:
            for line in handle:
                if not line.strip():
                    continue
                payload = json.loads(line)
                if not isinstance(payload, dict):
                    return None
                event_ids.add(str(payload.get("event_id") or ""))
        return event_ids
    except (OSError, ValueError):
        return None


def summarize_manifest(path: Path, manifest: Dict[str, object]) -> Dict[str, object]:
    timings = manifest.get("event_timings") or []
    if not isinstance(timings, list):
        timings = []
    latencies = []
    timing_by_id: Dict[str, int] = {}
    for item in timings:
        if isinstance(item, dict):
            value = _event_latency(item)
            if value is not None:
                latencies.append(value)
                event_id = str(item.get("event_id") or "")
                if event_id:
                    timing_by_id[event_id] = value
    final_ids = _load_final_event_ids(path)
    final_latencies = []
    if final_ids is not None:
        final_latencies = [
            value for event_id, value in timing_by_id.items() if event_id in final_ids
        ]
    return {
        "manifest": str(path),
        "course_id": manifest.get("course_id") or path.parent.name,
        "seq": manifest.get("seq") or "",
        "status": manifest.get("status") or "unknown",
        "source_filename": manifest.get("source_filename") or "",
        "audio_duration_ms": manifest.get("audio_duration_ms"),
        "run_limit_ms": manifest.get("run_limit_ms"),
        "last_processed_audio_ms": manifest.get("last_processed_audio_ms"),
        "tail_unprocessed_ms": manifest.get("tail_unprocessed_ms"),
        "event_count": len(latencies),
        "event_latencies_ms": latencies,
        "p50_ms": statistics.median(latencies) if latencies else None,
        "p95_ms": percentile(latencies, 0.95),
        "max_ms": max(latencies) if latencies else None,
        "final_event_count": len(final_ids) if final_ids is not None else None,
        "final_event_latencies_ms": final_latencies,
        "final_p50_ms": statistics.median(final_latencies) if final_latencies else None,
        "final_p95_ms": percentile(final_latencies, 0.95),
        "final_max_ms": max(final_latencies) if final_latencies else None,
        "timing_not_final_count": (
            len(timing_by_id) - len(final_latencies)
            if final_ids is not None
            else None
        ),
        "first_result_latency_ms": manifest.get("first_result_latency_ms"),
        "asr_connection_count": manifest.get("asr_connection_count"),
        "error": manifest.get("error"),
    }


def collect(run_root: Path, include_partial: bool = False) -> Dict[str, object]:
    courses: List[Dict[str, object]] = []
    warnings: List[str] = []
    for path in sorted(run_root.glob("*/manifest.json")):
        try:
            manifest = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            warnings.append(f"{path}: manifest 读取失败：{exc}")
            continue
        if not isinstance(manifest, dict):
            warnings.append(f"{path}: manifest 不是 JSON 对象")
            continue
        status = str(manifest.get("status") or "unknown")
        if status != "completed" and not include_partial:
            continue
        item = summarize_manifest(path, manifest)
        courses.append(item)
        if not item["event_latencies_ms"]:
            warnings.append(f"{path.parent.name}: 没有可用的 event_timings，未计入 P95")
        if item["final_event_count"] is None:
            warnings.append(
                f"{path.parent.name}: 没有可读的 events.jsonl，P95 只能使用全部 timing"
            )
        elif item["timing_not_final_count"]:
            warnings.append(
                f"{path.parent.name}: {item['timing_not_final_count']} 个 timing 不对应最终事件，已从最终 P95 排除"
            )
        if item["tail_unprocessed_ms"] not in (0, None):
            warnings.append(
                f"{path.parent.name}: tail_unprocessed_ms={item['tail_unprocessed_ms']}"
            )
        if status != "completed":
            warnings.append(f"{path.parent.name}: status={status}，不是完整课程")

    all_latencies = [
        value
        for item in courses
        for value in item["event_latencies_ms"]  # type: ignore[union-attr]
    ]
    final_coverage_complete = bool(courses) and all(
        item["final_event_count"] is not None for item in courses
    )
    all_final_latencies = [
        value
        for item in courses
        for value in item["final_event_latencies_ms"]  # type: ignore[union-attr]
    ]
    use_final = final_coverage_complete and bool(all_final_latencies)
    acceptance_latencies = all_final_latencies if use_final else all_latencies
    p95 = percentile(all_latencies, 0.95)
    final_p95 = percentile(all_final_latencies, 0.95)
    acceptance_p95 = final_p95 if use_final else p95
    complete_courses = [item for item in courses if item["status"] == "completed"]
    if len(acceptance_latencies) < MIN_EVENTS_FOR_P95:
        warnings.append(
            f"验收事件样本只有 {len(acceptance_latencies)} 个，P95 不稳定；至少 {MIN_EVENTS_FOR_P95} 个再下结论"
        )
    if not final_coverage_complete:
        warnings.append("并非所有课程都有 events.jsonl；不能把全部 timing 当作最终事件 P95")
    elif use_final and len(all_final_latencies) != len(all_latencies):
        warnings.append(
            f"最终事件 timing {len(all_final_latencies)} 个，全部 timing {len(all_latencies)} 个；两者不可混用"
        )
    return {
        "run_root": str(run_root.resolve()),
        "target_p95_ms": TARGET_P95_MS,
        "min_events_for_p95": MIN_EVENTS_FOR_P95,
        "course_count": len(courses),
        "complete_course_count": len(complete_courses),
        "event_count": len(all_latencies),
        "event_latencies_ms": all_latencies,
        "p50_ms": statistics.median(all_latencies) if all_latencies else None,
        "p95_ms": p95,
        "max_ms": max(all_latencies) if all_latencies else None,
        "final_event_count": sum(
            int(item["final_event_count"] or 0) for item in courses
        ) if final_coverage_complete else None,
        "final_event_latencies_ms": all_final_latencies,
        "final_p50_ms": statistics.median(all_final_latencies) if all_final_latencies else None,
        "final_p95_ms": final_p95,
        "final_max_ms": max(all_final_latencies) if all_final_latencies else None,
        "acceptance_event_count": len(acceptance_latencies),
        "acceptance_p95_ms": acceptance_p95,
        "meets_p95": acceptance_p95 is not None and acceptance_p95 <= TARGET_P95_MS,
        "all_tails_processed": all(
            item["tail_unprocessed_ms"] in (0, None) for item in courses
        ),
        "courses": courses,
        "warnings": warnings,
    }


def fmt(value: Optional[float]) -> str:
    return "-" if value is None else f"{value / 1000:.2f}s"


def to_markdown(result: Dict[str, object]) -> str:
    lines = [
        "# 延迟汇总",
        "",
        f"- 运行目录：`{result['run_root']}`",
        f"- 完整课程：{result['complete_course_count']}/{result['course_count']}",
        f"- 全部 timing：{result['event_count']}；最终事件：{result['final_event_count'] if result['final_event_count'] is not None else '未知'}",
        f"- 最终事件 P50 / P95 / max：{fmt(result['final_p50_ms'])} / {fmt(result['final_p95_ms'])} / {fmt(result['final_max_ms'])}",
        f"- 全部 timing P50 / P95 / max：{fmt(result['p50_ms'])} / {fmt(result['p95_ms'])} / {fmt(result['max_ms'])}",
        f"- 验收线 P95 ≤ {result['target_p95_ms'] / 1000:.0f}s：{'通过' if result['meets_p95'] else '未通过/样本不足'}",
        "",
        "| 课程 | 状态 | timing/最终 | 最终 P50 | 最终 P95 | 最终 max | 尾部未处理 |",
        "| --- | --- | ---: | ---: | ---: | ---: | ---: |",
    ]
    for item in result["courses"]:
        lines.append(
            "| %s | %s | %s | %s | %s | %s | %s |"
            % (
                item["seq"] or item["course_id"],
                item["status"],
                f"{item['event_count']}/{item['final_event_count'] if item['final_event_count'] is not None else '?'}",
                fmt(item["final_p50_ms"]),
                fmt(item["final_p95_ms"]),
                fmt(item["final_max_ms"]),
                item["tail_unprocessed_ms"],
            )
        )
    if result["warnings"]:
        lines.extend(["", "## 风险提示", ""])
        lines.extend(f"- {item}" for item in result["warnings"])
    return "\n".join(lines) + "\n"


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="汇总事件总延迟 P50/P95")
    parser.add_argument("--run-root", required=True, help="批处理运行根目录")
    parser.add_argument("--include-partial", action="store_true", help="也统计 partial/failed 课程")
    parser.add_argument("--out", default="", help="可选：写入 JSON 结果")
    args = parser.parse_args(argv)

    run_root = Path(args.run_root)
    if not run_root.is_dir():
        print(f"[错误] 目录不存在：{run_root}", file=sys.stderr)
        return 2
    result = collect(run_root, args.include_partial)
    payload = json.dumps(result, ensure_ascii=False, indent=2)
    if args.out:
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(payload + "\n", encoding="utf-8")
    print(to_markdown(result), end="")
    return 0


if __name__ == "__main__":
    sys.exit(main())
