"""教师收尾词：用“请坐/坐下”等明确反馈判断一次问答已经结束。

ASR 没有学生说话人标签，无法直接定位学生说完的时刻。教师明确让某个学生
坐下或回座位，是当前可观察到的、确定性较高的“本轮回答结束”信号。

只接受出现在片段尾部的收尾词：像“好请坐，那如果……怎么办呢”这种教师先
收尾、随后立刻提出新问题的长片段，不能把整段都判成上一轮的结束。
"""

from __future__ import annotations

_CLOSING_CUES = ("请坐", "坐下", "回座位")

# 下课仪式是整节课的收尾，不是一次回答后的“请坐”。一旦出现，当前开放事件
# 应在该片段起点闭合，避免把齐读、再见等仪式内容吞进上一个问答区间。
_COURSE_CLOSING_CUES = (
    "下课起立",
    "下课，同学们再见",
    "下课同学们再见",
    "同学们再见",
    "老师再见",
)

# 收尾词后仍允许跟随的少量语气词/称呼；超过这个长度视为教师又开了新话题。
_MAX_TRAILING_CHARS = 12
# 或者收尾词本身已落在片段最后 30% 的位置。
_MIN_NORMALIZED_POSITION = 0.7


def closing_cue_position(text: str) -> float | None:
    """返回收尾词在文本中的归一化位置；不是收尾句时返回 None。"""
    normalized = "".join((text or "").split())
    if not normalized:
        return None
    found = -1
    found_length = 0
    for cue in _CLOSING_CUES:
        index = normalized.rfind(cue)
        if index > found:
            found = index
            found_length = len(cue)
    if found < 0:
        return None
    position = found / len(normalized)
    trailing = len(normalized) - (found + found_length)
    if trailing <= _MAX_TRAILING_CHARS or position >= _MIN_NORMALIZED_POSITION:
        return position
    return None


def is_course_closing(text: str) -> bool:
    """是否出现明确的下课/再见仪式。"""
    normalized = "".join((text or "").split())
    return any(cue in normalized for cue in _COURSE_CLOSING_CUES)
