#!/usr/bin/env python3
"""真实音频 → PCM → 希沃流式 ASR → 意图分析 → 事件与 manifest。

用法：
    python3 scripts/run_course.py --seq 001 --max-duration-ms 300000
    python3 scripts/run_course.py --audio data/raw/001_0aa4115f.mp4 \
        --course-id 0aa4115fc0c7487080afd5a47c979363 --max-duration-ms 180000
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from classroom_intent.audio_qc import inspect_media, parse_audio_index  # noqa: E402
from classroom_intent.batch import CourseJob  # noqa: E402
from classroom_intent.course_runner import run_course_job  # noqa: E402


def _resolve_job(args) -> CourseJob:
    index = {row.seq: row for row in parse_audio_index(ROOT / "data/raw/audio_index.csv")}
    row = index.get(args.seq) if args.seq else None
    if args.audio:
        audio = Path(args.audio)
        course_id = args.course_id or (row.course_id if row else audio.stem)
        source_duration_ms = int(round((row.duration_s if row else 0) * 1000))
        seq = row.seq if row else ""
    elif row is not None:
        audio = ROOT / "data/raw" / row.filename
        course_id = args.course_id or row.course_id
        source_duration_ms = int(round(row.duration_s * 1000))
        seq = row.seq
    else:
        raise ValueError("必须提供 --audio，或用 --seq 指定 audio_index.csv 中的课程")
    if not audio.exists():
        raise ValueError(f"音频不存在：{audio}")
    if source_duration_ms <= 0:
        duration_s = float(inspect_media(audio).get("duration_s", 0) or 0)
        source_duration_ms = int(round(duration_s * 1000))
    return CourseJob(
        course_id=course_id,
        audio_path=str(audio),
        audio_duration_ms=source_duration_ms,
        seq=seq,
    )


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="真实课程端到端运行")
    parser.add_argument("--seq", default="", help="audio_index.csv 序号，如 001")
    parser.add_argument("--audio", default="", help="原始音频路径；与 --seq 二选一")
    parser.add_argument("--course-id", default="", help="课程标识，默认取索引中的课程ID")
    parser.add_argument("--run-root", default="data/runs", help="运行结果根目录")
    parser.add_argument("--max-duration-ms", type=int, default=0, help="只跑前 N 毫秒，0 为整课")
    parser.add_argument("--speed", type=float, default=1.0, help="回放倍率；实时性验收必须 1.0")
    parser.add_argument(
        "--analyzer",
        choices=("nlp", "rule", "none"),
        default="nlp",
        help="nlp=规则门控+平台 NLP+缓存；rule=仅规则；none=只出片段",
    )
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args(argv)

    try:
        job = _resolve_job(args)
    except (ValueError, OSError) as exc:
        print(f"[错误] {exc}", file=sys.stderr)
        return 2

    try:
        result = run_course_job(
            job=job,
            run_root=Path(args.run_root),
            analyzer_name=args.analyzer,
            speed=args.speed,
            max_duration_ms=args.max_duration_ms,
            quiet=args.quiet,
        )
    except KeyboardInterrupt:
        print("[中断] 已保留检查点，可用同一 course-id 继续", file=sys.stderr)
        return 130

    print(json.dumps(result.to_dict(), ensure_ascii=False), flush=True)
    if result.status == "failed":
        print(f"[失败] {result.error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
