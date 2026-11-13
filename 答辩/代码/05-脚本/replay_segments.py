#!/usr/bin/env python3
"""离线回放已保存的稳定片段，对比门控版本；不调用 ASR。

用法：
    python3 scripts/replay_segments.py \
        --segments data/runs/s3_full_017/<course>/segments.jsonl \
        --gate v2 --out data/replay/017_v2
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
import time
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from classroom_intent.asr import load_env_file  # noqa: E402
from classroom_intent.fsm import EventStateMachine  # noqa: E402
from classroom_intent.models import (  # noqa: E402
    ACTION_CANDIDATE,
    RunConfig,
    TranscriptSegment,
)
from classroom_intent.nlp import PlatformNlpAnalyzer  # noqa: E402
from classroom_intent.rules import analyze_text, should_consult_model  # noqa: E402
from classroom_intent.store import CourseStore  # noqa: E402


def load_segments(path: Path) -> list:
    seen = {}
    with path.open("r", encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if not line:
                continue
            payload = json.loads(line)
            if not payload.get("stable") or not str(payload.get("text", "")).strip():
                continue
            seen[payload["segment_id"]] = payload
    rows = sorted(seen.values(), key=lambda item: (item["end_ms"], item["start_ms"]))
    return [
        TranscriptSegment(
            course_id=item["course_id"],
            voice_id=item["voice_id"],
            index=int(item["index"]),
            start_ms=int(item["start_ms"]),
            end_ms=int(item["end_ms"]),
            text=item["text"],
            stable=True,
        )
        for item in rows
    ]


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="稳定片段离线回放，对比门控 v1/v2")
    parser.add_argument("--segments", required=True, help="segments.jsonl 路径")
    parser.add_argument("--gate", choices=("v1", "v2", "v3"), default="v3")
    parser.add_argument(
        "--prompt", default="", help="覆盖 SEEWO_LLM_PROMPT_VERSION，如 nlp-intent-v3"
    )
    parser.add_argument(
        "--refine", action="store_true", help="对空结论的终稿片段做二遍召回"
    )
    parser.add_argument("--out", required=True, help="输出目录")
    parser.add_argument("--cache", default="", help="NLP 缓存路径；默认放在输出目录")
    parser.add_argument("--limit", type=int, default=0, help="只回放前 N 个片段")
    parser.add_argument(
        "--fsm", action="store_true", help="把回放结论送入事件状态机，输出事件区间"
    )
    parser.add_argument(
        "--merge-gap-ms", type=int, default=5000, help="同类型候选合并窗口，默认 5000ms"
    )
    parser.add_argument(
        "--response-tail-ms",
        type=int,
        default=5000,
        help="事件终点在最后证据后的应答尾窗，默认 5000ms",
    )
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args(argv)

    segments = load_segments(Path(args.segments))
    if args.limit > 0:
        segments = segments[: args.limit]
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    shutil.rmtree(out_dir / "fsm", ignore_errors=True)
    cache_path = Path(args.cache) if args.cache else out_dir / "nlp_cache.sqlite3"

    env = dict(load_env_file(ROOT / ".env"))
    env["SEEWO_LLM_GATE_VERSION"] = args.gate
    env["SEEWO_LLM_CACHE_PATH"] = str(cache_path)
    if args.prompt:
        env["SEEWO_LLM_PROMPT_VERSION"] = args.prompt
    if args.refine:
        env["SEEWO_LLM_REFINE"] = "1"
    analyzer = PlatformNlpAnalyzer.from_env(env)
    store = None
    fsm = None
    if args.fsm and segments:
        store = CourseStore(out_dir / "fsm", segments[0].course_id)
        fsm = EventStateMachine(
            store=store,
            config=RunConfig(
                merge_gap_ms=args.merge_gap_ms,
                response_tail_ms=args.response_tail_ms,
                model_version=f"replay-{args.gate}",
                prompt_version="nlp-intent-v2",
            ),
        )

    records = []
    by_type = Counter()
    gated = 0
    candidates = 0
    started = time.monotonic()
    history = []
    try:
        for segment in segments:
            rule_decision = analyze_text(segment.text)
            gate_hit = should_consult_model(segment.text, args.gate)
            call_started = time.perf_counter()
            decision = analyzer.analyze(segment, history[-8:])
            elapsed_ms = int((time.perf_counter() - call_started) * 1000)
            if fsm is not None:
                fsm.handle_segment(segment, decision)
            if gate_hit:
                gated += 1
            if decision.action == ACTION_CANDIDATE:
                candidates += 1
                by_type.update(decision.intent_types)
            records.append(
                {
                    "segment_id": segment.segment_id,
                    "start_ms": segment.start_ms,
                    "end_ms": segment.end_ms,
                    "text": segment.text,
                    "gate_hit": gate_hit,
                    "rule_action": rule_decision.action,
                    "rule_intent_types": list(rule_decision.intent_types),
                    "model_action": decision.action,
                    "model_intent_types": list(decision.intent_types),
                    "model_confidence": decision.confidence,
                    "elapsed_ms": elapsed_ms,
                }
            )
            history.append(segment)
    finally:
        analyzer.close()

    fsm_events = []
    if fsm is not None and store is not None:
        fsm.end_course(segments[-1].end_ms if segments else 0)
        store.export_events()
        for event in store.list_events():
            fsm_events.append(
                {
                    "event_id": event.event_id,
                    "intent_types": event.intent_types,
                    "start_ms": event.start_ms,
                    "end_ms": event.end_ms,
                    "status": event.status,
                    "evidence_count": len(event.evidence),
                }
            )
        store.close()

    with (out_dir / "replay.jsonl").open("w", encoding="utf-8", newline="\n") as handle:
        for record in records:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")
    summary = {
        "segments_path": str(Path(args.segments).resolve()),
        "gate": args.gate,
        "segments": len(segments),
        "gated": gated,
        "candidates": candidates,
        "by_intent_type": dict(sorted(by_type.items())),
        "fsm_event_count": len(fsm_events),
        "fsm_events": fsm_events,
        "nlp_stats": dict(analyzer.stats),
        "wall_ms": int((time.monotonic() - started) * 1000),
        "cache_path": str(cache_path.resolve()),
        "replay_path": str((out_dir / "replay.jsonl").resolve()),
    }
    (out_dir / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    if not args.quiet:
        for record in records:
            if not record["gate_hit"]:
                continue
            print(
                json.dumps(
                    {
                        "start_ms": record["start_ms"],
                        "gate": record["gate_hit"],
                        "rule": record["rule_intent_types"],
                        "model": record["model_intent_types"],
                        "text": record["text"][:120],
                    },
                    ensure_ascii=False,
                )
            )
    print(json.dumps({"type": "replay_summary", **summary}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
