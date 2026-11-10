"""可解释的规则基线：先保证高精度与零模型成本，再作为 LLM 的预筛门控。

规则只做三件事：
1. 按标点切句，避免一句里的“上厕所/坐下”把另一句的有效邀请一起否掉；
2. 分别识别举手、起立作答、未指定动作的作答邀请；
3. 没有动作词时只归入未指定邀请，绝不补猜举手或起立。
"""

from __future__ import annotations

import re
from typing import List, Sequence, Tuple

from .models import (
    ACTION_CANDIDATE,
    ACTION_NONE,
    INTENT_ANSWER_UNSPECIFIED,
    INTENT_HAND_RAISE,
    INTENT_STAND_ANSWER,
    AnalysisDecision,
    TranscriptSegment,
)


_CLAUSE_SPLIT = re.compile(r"[，。！？；、,.!?;：:\n]+")
_SPACE = re.compile(r"\s+")

_HAND = ("举手", "把手举", "举起手", "手举起来", "举高手", "举手示意")
_STAND = ("起立", "站起来", "站起身", "起立回答")
_ANSWER = (
    "回答",
    "说说",
    "说一说",
    "讲讲",
    "讲一讲",
    "谁来",
    "你来",
    "请你来",
    "读一读",
    "读一下",
    "读读",
    "认一认",
    "认一下",
    "试试",
    "试一试",
    "想一想",
    "告诉大家",
    "大家一起说",
    "一起说",
    "念一遍",
    "复述",
    "背一背",
    "背一下",
)
_ADDRESS = ("请", "大家", "同学", "会的", "不会的", "你来", "谁来", "我们")
_IMPERATIVE = ("请", "大家", "同学", "会的", "不会的", "我们来", "把", "来")
_EXCLUDE = (
    "上厕所",
    "上洗手间",
    "洗手间",
    "厕所",
    "听不清",
    "听不到",
    "没听清",
    "设备",
    "故障",
    "麦克风",
    "拿",
    "取",
    "捡",
    "坐下",
    "请坐",
    "安静",
    "纪律",
    "不要说话",
    "别说话",
    "起立问好",
    "老师好",
    "同学们好",
    "上课",
    "下课",
    "举手之劳",
    "挥手",
    "招手",
    "鼓掌",
    "拍手",
)
_GREETING = ("起立问好", "老师好", "同学们好", "上课", "下课", "问好")
_RHETORICAL = ("是不是", "对不对", "好不好", "对吗", "行不行", "可以吗")
_RHETORICAL_INVITE = ("谁", "请", "你", "大家", "同学", "会的", "不会的")


def _normalize(text: str) -> str:
    return _SPACE.sub("", text or "")


def _has_any(text: str, patterns: Sequence[str]) -> bool:
    return any(item in text for item in patterns)


def _is_excluded(clause: str) -> bool:
    return _has_any(clause, _EXCLUDE)


def analyze_text(text: str) -> AnalysisDecision:
    normalized = _normalize(text)
    if not normalized:
        return AnalysisDecision()

    hand = False
    stand = False
    unspecified = False
    for clause in _CLAUSE_SPLIT.split(normalized):
        if not clause or _is_excluded(clause):
            continue
        answer_context = (
            _has_any(clause, _ANSWER)
            or _has_any(clause, _ADDRESS)
            or _has_any(clause, _IMPERATIVE)
        )
        has_hand = _has_any(clause, _HAND)
        has_stand = _has_any(clause, _STAND)
        if has_stand and _has_any(clause, _GREETING):
            has_stand = False
        if has_hand and answer_context:
            hand = True
        if has_stand and not _has_any(clause, _GREETING) and answer_context:
            stand = True
        if has_hand or has_stand:
            continue
        if not _has_any(clause, _ANSWER):
            continue
        if _has_any(clause, _RHETORICAL) and not _has_any(clause, _RHETORICAL_INVITE):
            continue
        unspecified = True

    types: List[str] = []
    if hand:
        types.append(INTENT_HAND_RAISE)
    if stand:
        types.append(INTENT_STAND_ANSWER)
    if not types and unspecified:
        types.append(INTENT_ANSWER_UNSPECIFIED)
    if not types:
        return AnalysisDecision(action=ACTION_NONE)
    confidence = 0.9 if (hand or stand) else 0.75
    return AnalysisDecision(
        action=ACTION_CANDIDATE,
        intent_types=tuple(types),
        confidence=confidence,
    )


class RuleIntentAnalyzer:
    model_version = "rule-v1"
    prompt_version = "rule-v1"

    def analyze(
        self, segment: TranscriptSegment, history: Sequence[TranscriptSegment]
    ) -> AnalysisDecision:
        return analyze_text(segment.text)


def has_trigger(text: str) -> bool:
    """LLM 预筛：无任何动作/邀请词时不必调用模型。"""
    return analyze_text(text).action == ACTION_CANDIDATE
