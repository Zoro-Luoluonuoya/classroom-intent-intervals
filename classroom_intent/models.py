from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Dict, Iterable, List, Optional, Sequence, Tuple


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


def normalize_intent_types(values: Iterable[str]) -> List[str]:
    normalized: List[str] = []
    for value in values:
        if value not in INTENT_TYPES:
            raise ValueError(f"未知互动类型: {value}")
        if value not in normalized:
            normalized.append(value)
    return normalized


def make_event_id(
    course_id: str, intent_types: Iterable[str], start_ms: int, evidence_text: str
) -> str:
    if isinstance(intent_types, str):
        intent_types = [intent_types]
    canonical = ",".join(sorted(normalize_intent_types(intent_types)))
    raw = "|".join(
        [course_id, canonical, str(start_ms), normalize_text(evidence_text)]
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
    # 仅用于内部修订：记录该片段当时支持的意图类型，不进入对外事件契约。
    intent_types: Tuple[str, ...] = ()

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
    intent_types: List[str]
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
        self.intent_types = normalize_intent_types(self.intent_types)
        if not self.intent_types:
            raise ValueError("事件至少需要一个互动类型")
        if self.end_ms is not None and self.end_ms < self.start_ms:
            raise ValueError("事件结束时间不能早于开始时间")

    @property
    def intent_type(self) -> str:
        """主类型，仅用于向后兼容；多标签以 intent_types 为准。"""
        return self.intent_types[0]

    @property
    def last_evidence_end_ms(self) -> int:
        if not self.evidence:
            return self.start_ms
        return max(item.end_ms for item in self.evidence)

    def to_dict(self) -> Dict[str, object]:
        return {
            "event_id": self.event_id,
            "course_id": self.course_id,
            "intent_types": list(self.intent_types),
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
    intent_types: Tuple[str, ...] = field(default_factory=tuple)
    intent_type: Optional[str] = None
    confidence: float = 0.0
    close_reason: Optional[str] = None
    close_at_ms: Optional[int] = None

    def __post_init__(self) -> None:
        if self.action not in ACTIONS:
            raise ValueError(f"未知分析动作: {self.action}")
        declared: List[str] = list(self.intent_types)
        if self.intent_type is not None:
            declared.insert(0, self.intent_type)
        normalized = tuple(normalize_intent_types(declared))
        object.__setattr__(self, "intent_types", normalized)
        object.__setattr__(self, "intent_type", normalized[0] if normalized else None)
        if self.action == ACTION_CANDIDATE:
            if not normalized:
                raise ValueError("candidate 必须提供至少一个合法 intent_type")
            if not 0.0 <= self.confidence <= 1.0:
                raise ValueError("confidence 必须在 0 到 1 之间")
        if self.action == ACTION_CLOSE and self.close_reason not in CLOSE_REASON_TO_STATUS:
            raise ValueError("close 必须提供合法 close_reason")


@dataclass(frozen=True)
class RunConfig:
    merge_gap_ms: int = 5_000
    no_response_timeout_ms: int = 30_000
    response_tail_ms: int = 5_000
    relay_window_ms: int = 20_000
    name_lead_ms: int = 5_000
    model_version: str = "fake-intent-v1"
    prompt_version: str = "fake-prompt-v1"

    def __post_init__(self) -> None:
        if self.merge_gap_ms < 0:
            raise ValueError("merge_gap_ms 不能为负数")
        if self.no_response_timeout_ms <= 0:
            raise ValueError("no_response_timeout_ms 必须为正数")
        if self.response_tail_ms < 0:
            raise ValueError("response_tail_ms 不能为负数")
        if self.relay_window_ms <= 0:
            raise ValueError("relay_window_ms 必须为正数")
        if self.name_lead_ms < 0:
            raise ValueError("name_lead_ms 不能为负数")
