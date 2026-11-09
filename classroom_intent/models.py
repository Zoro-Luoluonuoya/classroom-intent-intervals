from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Dict, List, Optional


INTENT_HAND_RAISE = "invite_hand_raise"
INTENT_STAND_ANSWER = "invite_stand_answer"
INTENT_ANSWER_UNSPECIFIED = "invite_answer_unspecified"

INTENT_TYPES = {
    INTENT_HAND_RAISE,
    INTENT_STAND_ANSWER,
    INTENT_ANSWER_UNSPECIFIED,
}

CLOSE_REASON_TO_STATUS = {
    "response_completed": "closed_completed",
    "no_response": "closed_no_response",
    "superseded": "closed_superseded",
    "course_end": "closed_course_end",
    "interrupted": "closed_interrupted",
}

ACTION_NONE = "none"
ACTION_CANDIDATE = "candidate"
ACTION_CLOSE = "close"
ACTIONS = {ACTION_NONE, ACTION_CANDIDATE, ACTION_CLOSE}


def utc_now() -> str:
    return (
        datetime.now(timezone.utc)
        .isoformat(timespec="milliseconds")
        .replace("+00:00", "Z")
    )


def normalize_text(text: str) -> str:
    return "".join(text.split()).lower()


def make_event_id(
    course_id: str, intent_type: str, start_ms: int, evidence_text: str
) -> str:
    raw = "|".join(
        [course_id, intent_type, str(start_ms), normalize_text(evidence_text)]
    )
    return "evt_" + hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


@dataclass(frozen=True)
class TranscriptSegment:
    course_id: str
    voice_id: str
    index: int
    start_ms: int
    end_ms: int
    text: str
    stable: bool = True
    final: bool = False

    def __post_init__(self) -> None:
        if not self.course_id:
            raise ValueError("course_id 不能为空")
        if not self.voice_id:
            raise ValueError("voice_id 不能为空")
        if self.index < 0:
            raise ValueError("index 不能为负数")
        if self.start_ms < 0 or self.end_ms < self.start_ms:
            raise ValueError("片段起止时间不合法")

    @property
    def segment_id(self) -> str:
        return f"{self.course_id}:{self.voice_id}:{self.index}"

    def to_dict(self) -> Dict[str, object]:
        return {
            "segment_id": self.segment_id,
            "course_id": self.course_id,
            "voice_id": self.voice_id,
            "index": self.index,
            "start_ms": self.start_ms,
            "end_ms": self.end_ms,
            "text": self.text,
            "stable": self.stable,
            "final": self.final,
        }


@dataclass(frozen=True)
class Evidence:
    segment_id: str
    start_ms: int
    end_ms: int
    text: str

    def to_dict(self) -> Dict[str, object]:
        return {
            "segment_id": self.segment_id,
            "start_ms": self.start_ms,
            "end_ms": self.end_ms,
            "text": self.text,
        }


@dataclass
class Event:
    event_id: str
    course_id: str
    intent_type: str
    start_ms: int
    end_ms: Optional[int]
    status: str
    evidence: List[Evidence] = field(default_factory=list)
    confidence: float = 0.0
    revision: int = 1
    model_version: str = "fake-intent-v1"
    prompt_version: str = "fake-prompt-v1"
    created_at: str = field(default_factory=utc_now)
    updated_at: str = field(default_factory=utc_now)

    def __post_init__(self) -> None:
        if self.intent_type not in INTENT_TYPES:
            raise ValueError(f"未知互动类型: {self.intent_type}")
        if self.end_ms is not None and self.end_ms < self.start_ms:
            raise ValueError("事件结束时间不能早于开始时间")

    @property
    def last_evidence_end_ms(self) -> int:
        if not self.evidence:
            return self.start_ms
        return max(item.end_ms for item in self.evidence)

    def to_dict(self) -> Dict[str, object]:
        return {
            "event_id": self.event_id,
            "course_id": self.course_id,
            "intent_type": self.intent_type,
            "start_ms": self.start_ms,
            "end_ms": self.end_ms,
            "status": self.status,
            "evidence": [item.to_dict() for item in self.evidence],
            "confidence": self.confidence,
            "revision": self.revision,
            "model_version": self.model_version,
            "prompt_version": self.prompt_version,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }


@dataclass(frozen=True)
class AnalysisDecision:
    action: str = ACTION_NONE
    intent_type: Optional[str] = None
    confidence: float = 0.0
    close_reason: Optional[str] = None
    close_at_ms: Optional[int] = None

    def __post_init__(self) -> None:
        if self.action not in ACTIONS:
            raise ValueError(f"未知分析动作: {self.action}")
        if self.action == ACTION_CANDIDATE:
            if self.intent_type not in INTENT_TYPES:
                raise ValueError("candidate 必须提供合法 intent_type")
            if not 0.0 <= self.confidence <= 1.0:
                raise ValueError("confidence 必须在 0 到 1 之间")
        if self.action == ACTION_CLOSE and self.close_reason not in CLOSE_REASON_TO_STATUS:
            raise ValueError("close 必须提供合法 close_reason")


@dataclass(frozen=True)
class RunConfig:
    merge_gap_ms: int = 5_000
    no_response_timeout_ms: int = 30_000
    model_version: str = "fake-intent-v1"
    prompt_version: str = "fake-prompt-v1"

    def __post_init__(self) -> None:
        if self.merge_gap_ms < 0:
            raise ValueError("merge_gap_ms 不能为负数")
        if self.no_response_timeout_ms <= 0:
            raise ValueError("no_response_timeout_ms 必须为正数")
