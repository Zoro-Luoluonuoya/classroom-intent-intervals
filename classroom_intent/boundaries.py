"""事件边界规则：识别教师明确转入新问答回合的提示词。

ASR 没有教师/学生说话人标签，无法直接知道“谁在什么时候说完”。这里只处理
确定性较高的一类边界：教师说出“下一题、第一题、用自己的话、还有别的”等
新任务提示时，即使与上一候选间隔不足合并窗口，也应另起事件。
"""

from __future__ import annotations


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
)


_RELAY_CUES = (
    "然后呢",
    "接下来轮到",
    "轮到谁",
    "接着说",
    "继续说",
    "再接着说",
)


_NEW_TASK_PREFIXES = (
    "每一组",
    "每组",
)


def starts_new_interaction(text: str) -> bool:
    normalized = "".join((text or "").split())
    if normalized.startswith(_NEW_TASK_PREFIXES):
        return True
    return any(cue in normalized for cue in _NEW_INTERACTION_CUES)


def continues_same_interaction(text: str) -> bool:
    """教师把同一问题交给下一位学生继续回答，而不是开启新问题。"""
    normalized = "".join((text or "").split())
    return any(cue in normalized for cue in _RELAY_CUES)

