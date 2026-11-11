#!/usr/bin/env python3
"""用已保存的逐片段决策做确定性事件重放，不调用 ASR 或 NLP。

用途：快速验证 FSM/边界/后处理改动，保证每次对比使用完全相同的模型结论。

用法：
    python3 scripts/replay_decisions.py \
        --segments data/runs/s3_full_017_pacer/<course>/segments.jsonl \
        --replay data/replay/017_close_v8/replay.jsonl \
        --out data/replay/017_postfilter \
        --postfilter
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from classroom_intent.fsm import EventStateMachine  # noqa: E402
from classroom_intent.models import (  # noqa: E402
    ACTION_CANDIDATE,
    AnalysisDecision,
    RunConfig,
    TranscriptSegment,
)
from classroom_intent.postfilter import refine_decision  # noqa: E402
from classroom_intent.store import CourseStore  # noqa: E402


def load_segments(path: Path) -> list[TranscriptSegment]:
    seen = {}
    with path.open("r", encoding="utf-8") as handle:
        for line in handle:
            if not line.strip():
                continue
            item = json.loads(line)
            if not item.get("stable") or not str(item.get("text", "")).strip():
                continue
            seen[item["segment_id"]] = item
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


def load_decisions(path: Path) -> dict[str, AnalysisDecision]:
    decisions = {}
    with path.open("r", encoding="utf-8") as handle:
        for line in handle:
            if not line.strip():
                continue
            item = json.loads(line)
            action = str(item.get("model_action") or "none")
            types = tuple(item.get("model_intent_types") or ())
            if action == ACTION_CANDIDATE and not types:
                action = "none"
            decisions[item["segment_id"]] = AnalysisDecision(
                action=action,
                intent_types=types,
                confidence=float(item.get("model_confidence") or 0.0),
            )
    return decisions


def load_combined(path: Path) -> tuple[list[TranscriptSegment], dict[str, AnalysisDecision]]:
    """加载自包含的 decisions.jsonl：同时含片段与已保存决策。"""
    segments = []
    decisions = {}
    with path.open("r", encoding="utf-8") as handle:
        for line in handle:
            if not line.strip():
                continue
            item = json.loads(line)
            segment = TranscriptSegment(
                course_id=item["course_id"],
                voice_id=item["voice_id"],
                index=int(item["index"]),
                start_ms=int(item["start_ms"]),
                end_ms=int(item["end_ms"]),
                text=item["text"],
                stable=True,
            )
            segments.append(segment)
            action = str(item.get("model_action") or "none")
            types = tuple(item.get("model_intent_types") or ())
            if action == ACTION_CANDIDATE and not types:
                action = "none"
            decisions[segment.segment_id] = AnalysisDecision(
                action=action,
                intent_types=types,
                confidence=float(item.get("model_confidence") or 0.0),
            )
    segments.sort(key=lambda item: (item.end_ms, item.start_ms))
    return segments, decisions


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="确定性决策重放")
    parser.add_argument("--segments", help="segments.jsonl 路径")
    parser.add_argument("--replay", help="已有 replay.jsonl")
    parser.add_argument(
        "--decisions",
        help="自包含 decisions.jsonl；提供后不需要 --segments/--replay",
    )
    parser.add_argument("--out", required=True)
    parser.add_argument("--postfilter", action="store_true", help="启用 postfilter")
    parser.add_argument("--merge-gap-ms", type=int, default=5000)
    parser.add_argument("--response-tail-ms", type=int, default=5000)
    parser.add_argument("--limit-ms", type=int, default=1200000)
    args = parser.parse_args(argv)

    if args.decisions:
        segments, decisions = load_combined(Path(args.decisions))
    else:
        if not args.segments or not args.replay:
            parser.error("需要 --decisions，或同时提供 --segments 和 --replay")
        segments = load_segments(Path(args.segments))
        decisions = load_decisions(Path(args.replay))
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    shutil.rmtree(out_dir / "fsm", ignore_errors=True)
    store = CourseStore(out_dir / "fsm", segments[0].course_id if segments else "empty")
    fsm = EventStateMachine(
        store=store,
        config=RunConfig(
            merge_gap_ms=args.merge_gap_ms,
            response_tail_ms=args.response_tail_ms,
            model_version="replay-decisions",
            prompt_version="saved-decisions",
        ),
    )

    missing = 0
    changed = 0
    try:
        for segment in segments:
            decision = decisions.get(segment.segment_id)
            if decision is None:
                missing += 1
                continue
            refined = refine_decision(segment, decision) if args.postfilter else decision
            if refined != decision:
                changed += 1
            fsm.handle_segment(segment, refined)
        fsm.end_course(segments[-1].end_ms if segments else 0)
        store.export_events()
        events = [
            event
            for event in store.list_events()
            if event.start_ms < args.limit_ms
        ]
        out_path = out_dir / "events_0-1200.jsonl"
        with out_path.open("w", encoding="utf-8", newline="\n") as handle:
            for event in events:
                handle.write(json.dumps(event.to_dict(), ensure_ascii=False) + "\n")
        summary = {
            "segments": len(segments),
            "missing_decisions": missing,
            "postfilter_enabled": bool(args.postfilter),
            "postfilter_changed": changed,
            "events": len(events),
            "events_path": str(out_path.resolve()),
        }
        (out_dir / "summary.json").write_text(
            json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        print(json.dumps({"type": "decision_replay", **summary}, ensure_ascii=False))
    finally:
        store.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
