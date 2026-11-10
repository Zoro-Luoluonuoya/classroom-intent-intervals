#!/usr/bin/env python3
"""复现“候选事件被撤回后，前一个事件仍保持误关”的状态机缺陷。

场景：
1. 片段 A 打开事件 A；
2. 片段 B 以不同意图打开候选事件 B，事件 A 被以 B.start_ms 结束并标为
   closed_superseded；
3. 片段 B 的终稿判定为 ACTION_NONE，候选事件 B 被撤回。

期望：事件 A 恢复为 open，end_ms=None，并重新成为 active event。
现状：事件 A 仍为 closed_superseded，active_event_id=None。

本脚本只使用临时目录和合成片段，不调用 ASR/NLP，不读写真实运行数据。

用法：
    python3 scripts/reproduce_retraction_state.py
    python3 scripts/reproduce_retraction_state.py --fail-on-bug
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from classroom_intent.fsm import EventStateMachine
from classroom_intent.models import (
    ACTION_CANDIDATE,
    ACTION_NONE,
    AnalysisDecision,
    RunConfig,
    TranscriptSegment,
)
from classroom_intent.store import CourseStore


def segment(index: int, start_ms: int, end_ms: int, text: str, *, stable: bool) -> TranscriptSegment:
    return TranscriptSegment(
        course_id="synthetic_course",
        voice_id="synthetic_voice",
        index=index,
        start_ms=start_ms,
        end_ms=end_ms,
        text=text,
        stable=stable,
    )


def snapshot(events) -> list:
    return [
        {
            "event_id": event.event_id,
            "status": event.status,
            "start_ms": event.start_ms,
            "end_ms": event.end_ms,
            "intent_types": list(event.intent_types),
        }
        for event in events
    ]


def run() -> dict:
    with tempfile.TemporaryDirectory() as root:
        store = CourseStore(Path(root), "synthetic_course")
        try:
            fsm = EventStateMachine(
                store=store,
                config=RunConfig(merge_gap_ms=1000, no_response_timeout_ms=5000),
            )

            first = segment(0, 1000, 2000, "会的同学请举手回答", stable=True)
            fsm.handle_segment(
                first,
                AnalysisDecision(
                    action=ACTION_CANDIDATE,
                    intent_type="invite_hand_raise",
                    confidence=0.9,
                ),
            )
            first_event_id = store.active_event_id()

            provisional = segment(1, 5000, 5600, "李四成", stable=False)
            fsm.handle_segment(
                provisional,
                AnalysisDecision(
                    action=ACTION_CANDIDATE,
                    intent_type="invite_answer_unspecified",
                    confidence=0.5,
                ),
            )
            after_candidate = snapshot(store.list_events())

            final = segment(1, 5000, 5600, "大家安静一下", stable=True)
            fsm.revise_segment(final, AnalysisDecision(action=ACTION_NONE))

            after_retraction = snapshot(store.list_events())
            first_after = next(
                item for item in after_retraction if item["event_id"] == first_event_id
            )
            bug_reproduced = (
                first_after["status"] == "closed_superseded"
                and first_after["end_ms"] == 5000
                and store.active_event_id() is None
            )
            expected = {
                "status": "open",
                "end_ms": None,
                "active_event_id": first_event_id,
            }
            return {
                "bug_reproduced": bug_reproduced,
                "first_event_id": first_event_id,
                "after_candidate": after_candidate,
                "after_retraction": after_retraction,
                "active_event_id_after_retraction": store.active_event_id(),
                "expected": expected,
            }
        finally:
            store.close()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--fail-on-bug",
        action="store_true",
        help="复现到缺陷时返回非零退出码，供回归检查使用",
    )
    args = parser.parse_args()
    result = run()
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if args.fail_on_bug and result["bug_reproduced"]:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
