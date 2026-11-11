"""事件边界规则：识别教师明确转入新问答回合的提示词。

ASR 没有教师/学生说话人标签，无法直接知道“谁在什么时候说完”。这里只处理
确定性较高的一类边界：教师说出“下一题、第一题、用自己的话、还有别的”等
新任务提示时，即使与上一候选间隔不足合并窗口，也应另起事件。
"""

from __future__ import annotations

import re


_SENTENCE_SPLIT = re.compile(r"(?<=[。！？!?])")


_NEW_INTERACTION_CUES = (
    "下一题",
    "下一道",
    "第一题",
    "第二题",
    "第三题",
    "第四题",
    "第五题",
    "用自己的话",
    "还有别的",
    "换一个",
    "再看一个",
    "接下来看",
    "我们来看",
    "现在看",
    "再来一个",
    "再来读一次",
    "再读一次",
    "再读一遍",
    "再读一下",
)


_RELAY_CUES = (
    "然后呢",
    "接下来轮到",
    "轮到谁",
    "接着说",
    "继续说",
    "再接着说",
    "再说一遍",
)


_NEW_TASK_PREFIXES = (
    "每一组",
    "每组",
)


_QUESTION_ROUND_WORDS = (
    "多少",
    "什么",
    "怎么",
    "为什么",
    "哪",
    "谁",
    "几",
)


_SAME_TASK_REFERENCES = (
    "这个题",
    "这道题",
    "这题",
    "这道",
    "本题",
    "他这个题",
    "它这个题",
)


_CONTINUATION_PREFIXES = (
    "还有",
    "再",
    "接着",
    "然后",
    "那",
    "好",
    "那么",
    "接下来",
    "再看",
    "我们来看",
    "请你",
    "你说",
    "请",
    "对不对",
    "是不是",
    "可以吗",
    "会吗",
    "对吗",
)


def starts_new_interaction(text: str) -> bool:
    normalized = "".join((text or "").split())
    if normalized.startswith(_NEW_TASK_PREFIXES):
        return True
    return any(cue in normalized for cue in _NEW_INTERACTION_CUES)


def starts_new_question_round(text: str) -> bool:
    """片段句首是否开启了另一道内容型问题。

    只覆盖确定性较高的情况：新片段的第一句带问号，且句首很早就出现
    “多少/什么/怎么/哪/谁”等疑问词。句首是“还有/再/那/好”等承接语时
    视为同一回合的追问，不拆。
    """
    normalized = "".join((text or "").split())
    if not normalized:
        return False
    first = _SENTENCE_SPLIT.split(normalized, 1)[0]
    if "？" not in first and "?" not in first:
        return False
    if first.startswith(_CONTINUATION_PREFIXES):
        return False
    if first[:1].isdigit():
        return False
    if any(cue in first for cue in _SAME_TASK_REFERENCES):
        return False
    if "有什么区别" in first:
        return True
    head = first[:8]
    return any(word in head for word in _QUESTION_ROUND_WORDS)


def continues_same_interaction(text: str) -> bool:
    """教师把同一问题交给下一位学生继续回答，而不是开启新问题。"""
    normalized = "".join((text or "").split())
    return any(cue in normalized for cue in _RELAY_CUES)


_QUESTION_CUES = (
    "吗",
    "呢",
    "什么",
    "怎么",
    "为什么",
    "哪",
    "谁",
    "多少",
    "几",
    "是不是",
    "对不对",
    "有没有",
)


def event_start_offset(text: str) -> float | None:
    """长片段中最后一个提问句的归一化起点。

    ASR 片段常把“教师讲解 + 提问 + 点名”粘在一起。事件起点应落在提问句，
    而不是整段讲解的开头。只在最后一个问句位于片段 20%–80% 时生效，避免
    把短片段或“提问后再补一句仪式性反问”的片段起点推到末尾。
    """
    normalized = "".join((text or "").split())
    if len(normalized) < 12:
        return None
    sentences = [item for item in _SENTENCE_SPLIT.split(normalized) if item]
    first = sentences[0]
    if (
        "？" in first
        or "?" in first
        or first.startswith(_NEW_TASK_PREFIXES)
        or any(cue in first for cue in _NEW_INTERACTION_CUES)
    ):
        return None
    total = len(normalized)
    positions = []
    position = 0
    for sentence in sentences:
        positions.append(position)
        position += len(sentence)
    question_indexes = [
        index
        for index, sentence in enumerate(sentences)
        if ("？" in sentence or "?" in sentence)
        and any(cue in sentence for cue in _QUESTION_CUES)
    ]
    if not question_indexes:
        return None
    # 连续问句视为同一提问回合（如“为什么……呢？你们知道吗？”），
    # 取这一串问句的起点，避免把起点推到末尾的附加反问上。
    first_question = question_indexes[-1]
    while first_question > 0 and first_question - 1 in question_indexes:
        first_question -= 1
    offset = positions[first_question] / total
    if 0.2 <= offset <= 0.8:
        return offset
    # 问句串起点过早时退回串内最后一个问句，保持原有“取末问句”的行为。
    offset = positions[question_indexes[-1]] / total
    if offset < 0.2 or offset > 0.8:
        return None
    return offset


def event_start_ms(segment) -> int:
    """在片段内部定位提问起点；找不到时退回片段起点。"""
    offset = event_start_offset(getattr(segment, "text", ""))
    if offset is None:
        return segment.start_ms
    duration = max(0, segment.end_ms - segment.start_ms)
    return segment.start_ms + int(duration * offset)

