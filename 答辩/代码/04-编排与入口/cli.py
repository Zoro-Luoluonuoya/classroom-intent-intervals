from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import List, Optional, Sequence, Tuple

from .adapters import load_fake_fixture
from .batch import BatchRunner, CourseOutcome, load_jobs
from .course_runner import run_course_job
from .models import Event, RunConfig
from .pipeline import Pipeline
from .store import CourseStore, _safe_course_dirname


EXIT_OK = 0
EXIT_INPUT_ERROR = 2
EXIT_NO_MATCH = 3


def _event_emitter(quiet: bool):
    def emit(event_type: str, event: Event) -> None:
        if quiet:
            return
        payload = {"type": event_type, "event": event.to_dict()}
        print(json.dumps(payload, ensure_ascii=False), flush=True)

    return emit


def _parse_range(value: str) -> Tuple[int, int]:
    try:
        start_text, end_text = value.split("-", 1)
        start_ms = int(start_text)
        end_ms = int(end_text)
    except (ValueError, AttributeError) as exc:
        raise argparse.ArgumentTypeError("range 格式应为 START-END，单位为毫秒") from exc
    if start_ms < 0 or end_ms <= start_ms:
        raise argparse.ArgumentTypeError("range 必须满足 0 <= START < END")
    return start_ms, end_ms


def _load_events(path: Path) -> List[Event]:
    if not path.exists():
        return []
    events: List[Event] = []
    with path.open("r", encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if not line:
                continue
            payload = json.loads(line)
            evidence_payload = payload.pop("evidence", [])
            from .models import Evidence

            events.append(
                Event(
                    event_id=payload["event_id"],
                    course_id=payload["course_id"],
                    intent_types=(
                        payload.get("intent_types") or [payload["intent_type"]]
                    ),
                    start_ms=payload["start_ms"],
                    end_ms=payload.get("end_ms"),
                    status=payload["status"],
                    evidence=[Evidence(**item) for item in evidence_payload],
                    confidence=payload.get("confidence", 0.0),
                    revision=payload.get("revision", 1),
                    model_version=payload.get("model_version", ""),
                    prompt_version=payload.get("prompt_version", ""),
                    created_at=payload.get("created_at", ""),
                    updated_at=payload.get("updated_at", ""),
                )
            )
    return events


def _select_events(
    events: Sequence[Event],
    at_ms: Optional[int] = None,
    time_range: Optional[Tuple[int, int]] = None,
) -> List[Event]:
    selected: List[Event] = []
    for event in events:
        if at_ms is not None:
            if event.start_ms <= at_ms and (
                event.end_ms is None or at_ms <= event.end_ms
            ):
                selected.append(event)
        elif time_range is not None:
            start_ms, end_ms = time_range
            if event.start_ms < end_ms and (
                event.end_ms is None or event.end_ms > start_ms
            ):
                selected.append(event)
    return selected


def _command_run(args: argparse.Namespace) -> int:
    fixture = load_fake_fixture(Path(args.fixture))
    store = CourseStore(Path(args.run_root), fixture.course_id)
    try:
        pipeline = Pipeline(
            store=store,
            config=RunConfig(),
            emit=_event_emitter(args.quiet),
        )
        result = pipeline.run_fixture(
            fixture, max_new_segments=args.max_new_segments
        )
        if not args.quiet:
            print(
                json.dumps(
                    {
                        "type": "run_summary",
                        "course_id": result.course_id,
                        "status": result.status,
                        "processed_new_segments": result.processed_new_segments,
                        "event_count": result.event_count,
                        "manifest_path": result.manifest_path,
                    },
                    ensure_ascii=False,
                ),
                flush=True,
            )
        return EXIT_OK
    finally:
        store.close()


def _command_lookup(args: argparse.Namespace) -> int:
    if (args.at_ms is None) == (args.range is None):
        print("lookup 必须且只能提供 --at-ms 或 --range 之一", file=sys.stderr)
        return EXIT_INPUT_ERROR
    course_dir = Path(args.run_root) / _safe_course_dirname(args.course)
    events = _load_events(course_dir / "events.jsonl")
    selected = _select_events(
        events, at_ms=args.at_ms, time_range=args.range
    )
    if not selected:
        print(
            json.dumps({"events": [], "message": "no_match"}, ensure_ascii=False)
        )
        return EXIT_NO_MATCH
    for event in selected:
        print(json.dumps(event.to_dict(), ensure_ascii=False))
    return EXIT_OK


def _command_batch(args: argparse.Namespace) -> int:
    if not 1 <= args.concurrency <= 8:
        print("concurrency 必须在 1 到 8 之间", file=sys.stderr)
        return EXIT_INPUT_ERROR
    jobs = load_jobs(Path(args.index), Path(args.raw_dir))
    if args.seq:
        wanted = {item.strip() for item in args.seq.split(",") if item.strip()}
        known = {job.seq for job in jobs}
        unknown = sorted(wanted - known)
        if unknown:
            print(f"未知课程序号：{','.join(unknown)}", file=sys.stderr)
            return EXIT_INPUT_ERROR
        jobs = [job for job in jobs if job.seq in wanted]
    missing = [job for job in jobs if not Path(job.audio_path).exists()]
    plan = {
        "course_count": len(jobs),
        "total_duration_h": round(
            sum(job.audio_duration_ms for job in jobs) / 3_600_000, 3
        ),
        "concurrency": args.concurrency,
        "missing": [job.to_dict() for job in missing],
        "courses": [job.to_dict() for job in jobs],
    }
    run_root = Path(args.run_root)
    run_root.mkdir(parents=True, exist_ok=True)
    plan_path = run_root / "batch_plan.json"
    plan_path.write_text(
        json.dumps(plan, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(
        json.dumps(
            {
                "type": "batch_plan",
                "courses": len(jobs),
                "missing": len(missing),
                "concurrency": args.concurrency,
                "plan_path": str(plan_path),
            },
            ensure_ascii=False,
        )
    )
    if missing:
        for job in missing:
            print(f"缺少音频：{job.audio_path}", file=sys.stderr)
        return EXIT_INPUT_ERROR
    if args.dry_run:
        return EXIT_OK

    def worker(job):
        result = run_course_job(
            job=job,
            run_root=run_root,
            analyzer_name=args.analyzer,
            speed=args.speed,
            max_duration_ms=args.max_duration_ms,
            quiet=True,
        )
        return CourseOutcome(
            course_id=job.course_id,
            status=result.status,
            event_count=result.event_count,
            elapsed_ms=result.elapsed_ms,
            error=result.error,
        )

    def progress(outcome: CourseOutcome) -> None:
        print(
            json.dumps(
                {"type": "course_done", **outcome.to_dict()},
                ensure_ascii=False,
            ),
            flush=True,
        )

    report = BatchRunner(
        run_root=run_root,
        jobs=jobs,
        worker=worker,
        concurrency=args.concurrency,
        resume=not args.no_resume,
        progress=progress,
    ).run()
    payload = report.to_dict()
    print(
        json.dumps(
            {
                "type": "batch_summary",
                "total": payload["total"],
                "completed": payload["completed"],
                "failed": payload["failed"],
                "partial": payload["partial"],
                "skipped": payload["skipped"],
                "manifest_path": str(run_root / "batch_manifest.json"),
            },
            ensure_ascii=False,
        ),
        flush=True,
    )
    return EXIT_OK if report.count("failed") == 0 else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="classroom_intent",
        description="课堂互动意图区间识别（S1 离线骨架）",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    run_parser = subparsers.add_parser("run", help="运行 fake ASR/LLM 离线夹具")
    run_parser.add_argument("--fixture", required=True, help="fake 课程夹具 JSON")
    run_parser.add_argument(
        "--run-root", default="data/runs", help="运行结果根目录，默认 data/runs"
    )
    run_parser.add_argument(
        "--max-new-segments",
        type=int,
        default=None,
        help="本次最多处理的新片段数；用于验证中断恢复",
    )
    run_parser.add_argument("--quiet", action="store_true", help="不打印事件流")
    run_parser.set_defaults(func=_command_run)

    lookup_parser = subparsers.add_parser(
        "lookup", help="按时间点或时间范围查询互动事件"
    )
    lookup_parser.add_argument("--course", required=True, help="课程标识")
    lookup_parser.add_argument(
        "--run-root", default="data/runs", help="运行结果根目录，默认 data/runs"
    )
    lookup_group = lookup_parser.add_mutually_exclusive_group(required=True)
    lookup_group.add_argument("--at-ms", type=int, help="查询时间点，单位毫秒")
    lookup_group.add_argument(
        "--range", type=_parse_range, help="查询时间范围，格式 START-END"
    )
    lookup_parser.set_defaults(func=_command_lookup)

    batch_parser = subparsers.add_parser(
        "batch", help="批量运行课程：默认生成计划并真实调用 ASR"
    )
    batch_parser.add_argument(
        "--index", default="data/raw/audio_index.csv", help="音频索引 CSV"
    )
    batch_parser.add_argument(
        "--raw-dir", default="data/raw", help="原始音频目录，只读"
    )
    batch_parser.add_argument(
        "--run-root", default="data/runs", help="运行结果根目录"
    )
    batch_parser.add_argument(
        "--concurrency", type=int, default=2, help="并发课程数，默认 2，范围 1–8"
    )
    batch_parser.add_argument(
        "--seq", default="", help="只跑指定序号，逗号分隔，如 001,002；默认全部"
    )
    batch_parser.add_argument(
        "--analyzer",
        choices=("nlp", "rule", "none"),
        default="nlp",
        help="nlp=规则门控+平台 NLP+缓存；rule=仅规则；none=只出片段",
    )
    batch_parser.add_argument(
        "--speed", type=float, default=1.0, help="回放倍率，批处理默认 1.0"
    )
    batch_parser.add_argument(
        "--max-duration-ms",
        type=int,
        default=0,
        help="每课只跑前 N 毫秒，0 为整课；烟测用",
    )
    batch_parser.add_argument(
        "--no-resume", action="store_true", help="忽略已完成 manifest，强制重跑"
    )
    batch_parser.add_argument(
        "--dry-run", action="store_true", help="只校验文件并生成计划，不调用 ASR"
    )
    batch_parser.set_defaults(func=_command_batch)
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except (OSError, ValueError, KeyError, json.JSONDecodeError) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return EXIT_INPUT_ERROR
