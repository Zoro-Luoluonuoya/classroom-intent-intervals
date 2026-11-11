"""分析结论的后处理：只处理高确定性的教师话语，不改模型原始判断。

两类规则：
1. 教师反馈、课堂齐说、确认性追问不是作答邀请，抑制候选；
2. “哪些算式 / 有没有用”这类内容型核对问句，模型偶尔漏判，规则补召回。

所有规则都要求文本里没有明确的作答邀请词，宁可漏抑制，也不扩大误杀。
"""

from __future__ import annotations

import re

from .addressing import mentions_named_response
from .models import (
    ACTION_CANDIDATE,
    INTENT_ANSWER_UNSPECIFIED,
    INTENT_HAND_RAISE,
    INTENT_STAND_ANSWER,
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
    "预备读",
    "预备走",
    "跟我读",
    "一起读",
    "一起来读",
    "大家一起读",
)
_CHORAL_INVITE_EXCEPTIONS = (
    "谁来",
    "你来",
    "请你",
    "谁来说",
    "举手",
    "起立",
    "站起来",
)
_QUESTION_WORDS = ("多少", "什么", "怎么", "为什么", "哪", "谁", "几个", "几")
_TRANSITION_LEADS = ("不太确定",)

# 这些片段常被模型判成作答邀请，但实际是课堂事务。判断放在“明确邀请词”
# 之前，因为“举手”“说一说”本身就出现在这些事务句里。
_COMPLETION_PHRASES = (
    "已经说完",
    "说完的同学",
    "画好了",
    "写好了",
    "做完了",
    "做好了",
    "圈好了",
    "完成的同学",
    "好了的同学",
)
_HELP_PHRASES = ("不会的举手问", "不会的举手", "不懂的举手", "有问题举手", "不会就问")
_MANAGEMENT_PHRASES = (
    "怎么了看见",
    "嘴巴控制不住",
    "看到我这边来",
    "不说话了啊",
    "不要说话",
    "别说话",
)
_PAIR_TASK_CUES = ("同桌", "两个人互相", "小组讨论", "小组交流", "小组内")
_PAIR_TASK_VERBS = ("说", "交流", "讨论", "读")
_TASK_INSTRUCTION_CUES = (
    "现在开始写",
    "拿出单行本",
    "拿出三行本",
    "拿出本子",
    "翻开书",
    "翻到第",
    "写在本上",
    "写在单行本上",
    "写三行本",
)
_TASK_ACTION_EXCEPTIONS = (
    "回答",
    "说一说",
    "说说",
    "读一读",
    "读一下",
    "讲讲",
    "讲一下",
    "你来回答",
    "请你来回答",
)
_SENTENCE_SPLIT = re.compile(r"(?<=[。！？!?])")


def _normalize(text: str) -> str:
    return "".join((text or "").split())


def _has_invite(text: str) -> bool:
    return any(cue in text for cue in _INVITE_STRONG)


def _is_task_instruction(normalized: str) -> bool:
    """任务布置/题目过渡，而不是作答邀请。

    只覆盖确定性较高的句式；出现“回答/说一说/读一读”等真实邀请动作时放行，
    避免把“接下来请你来回答第四题”整段误删。任务指令只有在片段开头附近
    才作为整段边界；长混合片段中后置的“拿本子/翻开书”不能吞掉前置互动。
    """
    cue_positions = [
        normalized.find(cue) for cue in _TASK_INSTRUCTION_CUES if cue in normalized
    ]
    if cue_positions and min(cue_positions) <= 30:
        cue_sentence = next(
            sentence
            for sentence in _SENTENCE_SPLIT.split(normalized)
            if any(cue in sentence for cue in _TASK_INSTRUCTION_CUES)
        )
        if "？" not in cue_sentence and "?" not in cue_sentence:
            return True
    if (
        normalized.find("根据") != -1
        and normalized.find("根据") <= 30
        and "写出" in normalized
        and ("第一个" in normalized or "右边" in normalized)
    ):
        return True
    if any(cue in normalized for cue in _TASK_ACTION_EXCEPTIONS):
        return False
    if (
        ("接下来" in normalized or "现在" in normalized)
        and min(
            [normalized.find(cue) for cue in ("接下来", "现在") if cue in normalized]
            or [10_000]
        )
        <= 30
        and "第" in normalized
        and "题" in normalized
        and "？" not in normalized
        and "?" not in normalized
    ):
        return True
    return False


def is_task_instruction(text: str) -> bool:
    """公开判据：任务布置/题目过渡，供后处理与 FSM 边界共用。"""
    return _is_task_instruction(_normalize(text))


def _is_confirmation_only(normalized: str) -> bool:
    """短确认句：教师在核对任务/答案，没有面向学生的作答邀请。"""
    if len(normalized) > 26:
        return False
    if not normalized.endswith(("吗？", "吗?", "吧？", "吧?")):
        return False
    if any(person in normalized for person in ("你", "谁", "大家", "同学", "请")):
        return False
    if "是不是" in normalized:
        return True
    return any(cue in normalized for cue in ("对吗", "是吗", "好吗", "行吗", "可以吗"))


def _is_non_target_cue(normalized: str) -> bool:
    """课堂事务片段：完成度、求助、纪律、同伴任务、教师复述、任务布置。"""
    if _is_task_instruction(normalized) or _is_confirmation_only(normalized):
        return True
    if any(cue in normalized for cue in _COMPLETION_PHRASES):
        return True
    if (
        any(cue in normalized for cue in _HELP_PHRASES)
        and "回答" not in normalized
    ):
        return True
    if any(cue in normalized for cue in _MANAGEMENT_PHRASES):
        return True
    if any(cue in normalized for cue in _PAIR_TASK_CUES) and any(
        cue in normalized for cue in _PAIR_TASK_VERBS
    ):
        return True
    if (
        ("已经知道了" in normalized or "已经知道" in normalized)
        and "？" not in normalized
        and "?" not in normalized
    ):
        return True
    return False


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
    if not normalized:
        return False
    if _is_non_target_cue(normalized):
        return True
    if any(cue in normalized for cue in _CHORAL) and not any(
        cue in normalized for cue in _CHORAL_INVITE_EXCEPTIONS
    ):
        return True
    if _has_invite(normalized):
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
    if any(
        cue in normalized for cue in ("有没有用", "有没有运用", "运用了没有")
    ) and ("？" in normalized or "?" in normalized):
        return True
    return False


def refine_decision(
    segment: TranscriptSegment, decision: AnalysisDecision
) -> AnalysisDecision:
    """在不改变原决策语义的前提下做保守增删。"""
    if (
        decision.action == ACTION_CANDIDATE
        and mentions_named_response(segment.text)
        and "举手" not in _normalize(segment.text)
    ):
        types = [
            intent_type
            for intent_type in decision.intent_types
            if intent_type
            not in (INTENT_HAND_RAISE, INTENT_ANSWER_UNSPECIFIED)
        ]
        if INTENT_STAND_ANSWER not in types:
            types.append(INTENT_STAND_ANSWER)
        return AnalysisDecision(
            action=ACTION_CANDIDATE,
            intent_types=tuple(types),
            confidence=decision.confidence,
        )
    if decision.action == ACTION_CANDIDATE and is_teacher_talk_only(segment.text):
        return AnalysisDecision()
    if decision.action != ACTION_CANDIDATE and is_content_check_question(segment.text):
        return AnalysisDecision(
            action=ACTION_CANDIDATE,
            intent_types=(INTENT_ANSWER_UNSPECIFIED,),
            confidence=0.7,
        )
    return decision
