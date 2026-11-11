"""分析结论的后处理：只处理高确定性的教师话语，不改模型原始判断。

两类规则：
1. 教师反馈、课堂齐说、确认性追问不是作答邀请，抑制候选；
2. “哪些算式 / 有没有用”这类内容型核对问句，模型偶尔漏判，规则补召回。

所有规则都要求文本里没有明确的作答邀请词，宁可漏抑制，也不扩大误杀。
"""

from __future__ import annotations

from .models import (
    ACTION_CANDIDATE,
    INTENT_ANSWER_UNSPECIFIED,
    AnalysisDecision,
    TranscriptSegment,
)


_INVITE_STRONG = (
    "你来",
    "你来说",
    "谁来说",
    "谁来",
    "谁说",
    "请你",
    "请同学",
    "请大家",
    "请回答",
    "请说说",
    "说说",
    "说一说",
    "回答一下",
    "举手",
    "起立",
    "站起来",
    "读一读",
    "读一下",
    "试试看",
)

_FEEDBACK_PREFIXES = ("啊对", "对啊", "对了", "嗯", "好的", "好，那", "好那", "是的")
_FEEDBACK_LEADS = ("对了", "对啊", "啊对", "是的", "没错", "对，")
_CONFIRMATION = ("理解了吗", "明白了吗", "听清楚了吗", "清楚了吗", "懂了吗", "听懂了吗")
_CHORAL = (
    "我们一起来把",
    "我们一起来说",
    "一起来把话说",
    "预备起",
    "跟我读",
    "一起读",
    "一起来读",
    "大家一起读",
)
_QUESTION_WORDS = ("多少", "什么", "怎么", "为什么", "哪", "谁", "几个", "几")
_TRANSITION_LEADS = ("不太确定",)


def _normalize(text: str) -> str:
    return "".join((text or "").split())


def _has_invite(text: str) -> bool:
    return any(cue in text for cue in _INVITE_STRONG)


def is_feedback_lead(text: str) -> bool:
    """片段是否以教师对学生回答的反馈开场。

    这类片段通常接在学生说完之后，可作为上一事件的结束边界；但片段本身
    仍可能是新问题，调用方应在收尾后继续处理其候选语义。
    """
    normalized = _normalize(text)
    return bool(normalized) and normalized.startswith(_FEEDBACK_LEADS)


def is_teacher_talk_only(text: str) -> bool:
    """教师反馈、课堂齐说或确认性追问，而不是面向学生的作答邀请。"""
    normalized = _normalize(text)
    if not normalized or _has_invite(normalized):
        return False

    if normalized.startswith(_TRANSITION_LEADS):
        return True
    if any(cue in normalized for cue in _CONFIRMATION):
        return True
    if any(cue in normalized for cue in _CHORAL):
        return True

    if normalized.startswith(_FEEDBACK_PREFIXES):
        if len(normalized) > 24:
            return False
        # “啊对啊，扎实一点吗”这类反馈句里只有语气性的“吗”，没有疑问词。
        return not any(word in normalized for word in _QUESTION_WORDS)
    return False


def is_content_check_question(text: str) -> bool:
    """内容型核对问句，例如“第一个有没有用？”“哪些算式运用了……”。"""
    normalized = _normalize(text)
    if not normalized:
        return False
    if "哪些算式" in normalized and ("有没有" in normalized or "运用" in normalized):
        return True
    if "有没有用" in normalized and ("？" in normalized or "?" in normalized):
        return True
    return False


def refine_decision(
    segment: TranscriptSegment, decision: AnalysisDecision
) -> AnalysisDecision:
    """在不改变原决策语义的前提下做保守增删。"""
    if decision.action == ACTION_CANDIDATE and is_teacher_talk_only(segment.text):
        return AnalysisDecision()
    if decision.action != ACTION_CANDIDATE and is_content_check_question(segment.text):
        return AnalysisDecision(
            action=ACTION_CANDIDATE,
            intent_types=(INTENT_ANSWER_UNSPECIFIED,),
            confidence=0.7,
        )
    return decision
