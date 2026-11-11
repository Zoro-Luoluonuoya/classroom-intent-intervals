"""可解释的规则基线：先保证高精度与零模型成本，再作为 LLM 的预筛门控。

规则只做三件事：
1. 按标点切句，避免一句里的“上厕所/坐下”把另一句的有效邀请一起否掉；
2. 分别识别举手、起立作答、未指定动作的作答邀请；
3. 没有动作词时只归入未指定邀请，绝不补猜举手或起立。
"""

from __future__ import annotations

import re
from typing import List, Sequence, Tuple

from .addressing import (
    MAX_ADDRESS_SEGMENT_MS,
    apply_individual_address_policy,
    trim_history_at_group,
)
from .models import (
    ACTION_CANDIDATE,
    ACTION_NONE,
    INTENT_ANSWER_UNSPECIFIED,
    INTENT_HAND_RAISE,
    INTENT_STAND_ANSWER,
    AnalysisDecision,
    TranscriptSegment,
)
from .postfilter import refine_decision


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
    "怎么说",
    "再说一遍",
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
# “……说一下/讲一下”后没有“来”时，通常是教师要求学生复述；
# “我们来说一下/用文字来说一下”是教师领讲，交给模型而不是规则硬判。
_TELL_REQUEST = ("说一下", "讲一下", "解释一下", "复述一下")
_TELL_LEADIN = (
    "来说一下",
    "来讲一下",
    "来解释一下",
    "来复述一下",
    "一起说",
    "一起来",
    "我们来说",
    "我们来讲",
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

# 课堂事务子句：完成度示意、求助、纪律、同伴任务。它们常带“举手/说一说”
# 等作答词，但不是在邀请学生回答，必须在子句级排除，避免污染三类指标。
_COMPLETION_CUES = (
    "已经说完",
    "说完的同学",
    "画好了",
    "写好了",
    "做完了",
    "做好了",
    "完成的同学",
    "完成的请",
    "好了的同学",
    "圈好了",
)
_HELP_CUES = ("不会的举手问", "不会的举手", "不懂的举手", "有问题举手", "不会就问")
_PAIR_TASK_CUES = ("同桌", "两个人互相", "小组讨论", "小组交流", "小组内")
_PAIR_TASK_VERBS = ("说", "交流", "讨论", "读")

# 模型门控 v2：比规则判定更宽，只负责“值不值得问模型”，不直接产出结论。
# 强疑问式通常不需要人称也会指向全班，例如“对不对”“可不可以”。
_MODEL_STRONG_QUESTION = (
    "对不对",
    "对还是不对",
    "对还是错",
    "是不是",
    "是还是不是",
    "可以不可以",
    "可不可以",
    "能不能",
    "有没有",
    "行不行",
    "好不好",
    "对吗",
    "可以吗",
    "谁来说",
    "谁可以",
    "谁来",
    "请你",
    "我问你",
    "请问",
)
_MODEL_QUESTION = (
    "什么",
    "怎么",
    "为什么",
    "哪",
    "谁",
    "多少",
    "吗",
    "呢",
)
_MODEL_ADDRESS = (
    "你",
    "大家",
    "同学",
    "我们",
    "请",
    "会的",
    "不会的",
    "谁来",
)
# 很短但语义完整的疑问句，不能仅按字数过滤。
_SHORT_QUESTION_OK = ("为什么", "怎么办", "怎么说", "然后呢", "还有呢", "什么呢", "多少呢")


def _normalize(text: str) -> str:
    return _SPACE.sub("", text or "")


def _has_any(text: str, patterns: Sequence[str]) -> bool:
    return any(item in text for item in patterns)


def _is_excluded(clause: str) -> bool:
    if _has_any(clause, _EXCLUDE):
        return True
    if _has_any(clause, _HAND):
        if _has_any(clause, _COMPLETION_CUES):
            return True
        if _has_any(clause, _HELP_CUES) and "回答" not in clause:
            return True
        if (
            "不要说话" in clause
            or "别说话" in clause
            or ("不要" in clause and "说话" in clause)
            or "安静" in clause
            or "纪律" in clause
        ):
            return True
    if _has_any(clause, _PAIR_TASK_CUES) and _has_any(clause, _PAIR_TASK_VERBS):
        return True
    return False


def analyze_text(text: str, duration_ms: int | None = None) -> AnalysisDecision:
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
        tell_request = _has_any(clause, _TELL_REQUEST) and not _has_any(
            clause, _TELL_LEADIN
        )
        if not _has_any(clause, _ANSWER) and not tell_request:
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
    types = list(
        apply_individual_address_policy(
            types, text, current_duration_ms=duration_ms
        )
    )
    if hand or stand:
        confidence = 0.9
    elif INTENT_STAND_ANSWER in types:
        confidence = 0.85
    else:
        confidence = 0.75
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
        decision = analyze_text(
            segment.text, duration_ms=segment.end_ms - segment.start_ms
        )
        history_texts = [
            item.text
            for item in history
            if item.segment_id != segment.segment_id
            and item.end_ms >= segment.start_ms - 30_000
            and item.start_ms <= segment.end_ms
            and item.end_ms - item.start_ms <= MAX_ADDRESS_SEGMENT_MS
        ]
        intent_types = apply_individual_address_policy(
            decision.intent_types,
            segment.text,
            trim_history_at_group(history_texts),
            current_duration_ms=segment.end_ms - segment.start_ms,
        )
        if intent_types == decision.intent_types:
            return refine_decision(segment, decision)
        return refine_decision(
            segment,
            AnalysisDecision(
                action=decision.action,
                intent_types=intent_types,
                confidence=decision.confidence,
            ),
        )


_NON_TARGET_CHORAL = ("一起说", "一起来说", "齐说", "一起读", "一起来读", "预备起")
_NON_TARGET_RITUAL = (
    "对不对",
    "是不是",
    "可以吗",
    "可以吧",
    "行不行",
    "好吗",
    "对吗",
    "了吧",
)


def is_non_target_short(text: str, max_chars: int = 30) -> bool:
    """识别“整段就是齐说/仪式性反问”的短片段。

    只对短片段生效，避免把“他说的对不对？我们一起来把话说一下”这类
    先有真实提问、后有齐说的长片段整段否掉。
    """
    normalized = _normalize(text)
    if not normalized or len(normalized) > max_chars:
        return False
    if _has_any(normalized, _NON_TARGET_CHORAL):
        return True
    tags = sum(1 for item in _NON_TARGET_RITUAL if item in normalized)
    if tags >= 2:
        return True
    if ("能" in normalized and "吗" in normalized) and "可以了吧" in normalized:
        return True
    return False


_STRONG_RULE_CUES = (
    "还可以怎么说",
    "可以怎么说呢",
    "你还可以怎么说",
)


def is_strong_rule_invitation(text: str) -> bool:
    """规则已能确定、且不应被模型空结论否决的邀请句。"""
    normalized = _normalize(text)
    return any(cue in normalized for cue in _STRONG_RULE_CUES)


def should_consult_model(text: str, version: str = "v3") -> bool:
    """模型门控：命中教师提问形式就交给模型判断。

    v1 只放行规则候选；v2 额外放行“疑问词 + 人称/强疑问式”；
    v3 放行任何疑问词（ASR 经常丢掉“你/大家”，教师直接问“等于什么呢？”）。
    门控只决定是否调用模型，不直接产出结论；纪律、设备、上下课问候等
    课堂事务仍在子句级排除。
    """
    if version not in ("v1", "v2", "v3"):
        raise ValueError("version 只支持 v1、v2 或 v3")
    if analyze_text(text).action == ACTION_CANDIDATE:
        return True
    if version == "v1":
        return False
    normalized = _normalize(text)
    if not normalized:
        return False
    for clause in _CLAUSE_SPLIT.split(normalized):
        if not clause or _is_excluded(clause):
            continue
        if _has_any(clause, _MODEL_STRONG_QUESTION):
            return True
        if version == "v2":
            if _has_any(clause, _MODEL_QUESTION) and _has_any(clause, _MODEL_ADDRESS):
                return True
        elif _has_any(clause, _MODEL_QUESTION):
            if len(clause) >= 4 or clause in _SHORT_QUESTION_OK:
                return True
    return False


def has_trigger(text: str) -> bool:
    """兼容旧接口：等价于模型门控 v2。"""
    return should_consult_model(text)
