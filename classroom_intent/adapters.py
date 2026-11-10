from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence

from .models import (
    ACTION_CANDIDATE,
    ACTION_CLOSE,
    ACTION_NONE,
    AnalysisDecision,
    TranscriptSegment,
)


@dataclass(frozen=True)
class FakeCourseFixture:
    course_id: str
    source_path: str
    source_sha256: str
    audio_duration_ms: int
    segments: Sequence[TranscriptSegment]
    decisions: Dict[str, AnalysisDecision]


def load_fake_fixture(path: Path) -> FakeCourseFixture:
    path = Path(path)
    with path.open("r", encoding="utf-8") as handle:
        raw = json.load(handle)

    course_id = str(raw["course_id"])
    audio_duration_ms = int(raw["audio_duration_ms"])
    if audio_duration_ms <= 0:
        raise ValueError("audio_duration_ms 必须为正数")

    segments: List[TranscriptSegment] = []
    decisions: Dict[str, AnalysisDecision] = {}
    for item in raw.get("segments", []):
        segment = TranscriptSegment(
            course_id=course_id,
            voice_id=str(item.get("voice_id", "fixture-voice")),
            index=int(item["index"]),
            start_ms=int(item["start_ms"]),
            end_ms=int(item["end_ms"]),
            text=str(item["text"]),
            stable=bool(item.get("stable", True)),
            final=bool(item.get("final", False)),
        )
        decision_raw = item.get("decision", {"action": ACTION_NONE})
        raw_intent_types = decision_raw.get("intent_types") or []
        if isinstance(raw_intent_types, str):
            raw_intent_types = [raw_intent_types]
        decision = AnalysisDecision(
            action=str(decision_raw.get("action", ACTION_NONE)),
            intent_types=tuple(str(item) for item in raw_intent_types),
            intent_type=(
                str(decision_raw["intent_type"])
                if decision_raw.get("intent_type") is not None
                else None
            ),
            confidence=float(decision_raw.get("confidence", 0.0)),
            close_reason=(
                str(decision_raw["close_reason"])
                if decision_raw.get("close_reason") is not None
                else None
            ),
            close_at_ms=(
                int(decision_raw["close_at_ms"])
                if decision_raw.get("close_at_ms") is not None
                else None
            ),
        )
        repeat = int(item.get("repeat", 1))
        if repeat < 1:
            raise ValueError("repeat 必须大于等于 1")
        for _ in range(repeat):
            segments.append(segment)
        decisions[segment.segment_id] = decision

    byte_value = path.read_bytes()
    source_sha256 = hashlib.sha256(byte_value).hexdigest()
    return FakeCourseFixture(
        course_id=course_id,
        source_path=str(path),
        source_sha256=source_sha256,
        audio_duration_ms=audio_duration_ms,
        segments=tuple(segments),
        decisions=decisions,
    )


class FakeAsrAdapter:
    def __init__(self, fixture: FakeCourseFixture) -> None:
        self.fixture = fixture

    def iter_segments(self) -> Iterable[TranscriptSegment]:
        return iter(self.fixture.segments)


class FakeIntentAnalyzer:
    def __init__(self, fixture: FakeCourseFixture) -> None:
        self.fixture = fixture

    def analyze(
        self, segment: TranscriptSegment, history: Sequence[TranscriptSegment]
    ) -> AnalysisDecision:
        return self.fixture.decisions.get(segment.segment_id, AnalysisDecision())
