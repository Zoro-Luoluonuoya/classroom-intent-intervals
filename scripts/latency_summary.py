#!/usr/bin/env python3
"""汇总一个批处理目录里的事件总延迟，输出 P50/P95/max 与完整性提示。

验收口径是事件级 ``total_latency = t_first_output - t_evidence_end``，对应
``manifest.event_timings[].latency_ms``。本脚本只读 manifest，不重跑 ASR/NLP。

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


def summarize_manifest(path: Path, manifest: Dict[str, object]) -> Dict[str, object]:
    timings = manifest.get("event_timings") or []
    if not isinstance(timings, list):
        timings = []
    latencies = []
    for item in timings:
        if isinstance(item, dict):
            value = _event_latency(item)
            if value is not None:
                latencies.append(value)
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
    p95 = percentile(all_latencies, 0.95)
    complete_courses = [item for item in courses if item["status"] == "completed"]
    if len(all_latencies) < MIN_EVENTS_FOR_P95:
        warnings.append(
            f"事件样本只有 {len(all_latencies)} 个，P95 不稳定；至少 {MIN_EVENTS_FOR_P95} 个再下结论"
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
        "meets_p95": p95 is not None and p95 <= TARGET_P95_MS,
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
        f"- 事件样本：{result['event_count']}",
        f"- P50 / P95 / max：{fmt(result['p50_ms'])} / {fmt(result['p95_ms'])} / {fmt(result['max_ms'])}",
        f"- 验收线 P95 ≤ {result['target_p95_ms'] / 1000:.0f}s：{'通过' if result['meets_p95'] else '未通过/样本不足'}",
        "",
        "| 课程 | 状态 | 事件数 | P50 | P95 | max | 尾部未处理 |",
        "| --- | --- | ---: | ---: | ---: | ---: | ---: |",
    ]
    for item in result["courses"]:
        lines.append(
            "| %s | %s | %s | %s | %s | %s | %s |"
            % (
                item["seq"] or item["course_id"],
                item["status"],
                item["event_count"],
                fmt(item["p50_ms"]),
                fmt(item["p95_ms"]),
                fmt(item["max_ms"]),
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
