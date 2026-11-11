"""D-016 点名策略：点名单个学生回答时，把未指定类型规范为站立作答。

ASR 没有学生名单，也没有说话人标签。本模块只做保守的可观察判断：
教师话语中出现一个独立的人名子句（如“朱雨辰，你来说说”“嗯，魏云清。”），
才把已经判定为作答邀请的 `invite_answer_unspecified` 替换为
`invite_stand_answer`。没有明确人名时绝不从普通邀请推断站立。
"""

from __future__ import annotations

import re
from typing import Iterable, List, Sequence, Tuple

from .models import INTENT_ANSWER_UNSPECIFIED, INTENT_STAND_ANSWER


# 常见单姓。只用于识别“像人名”的短子句，不能替代学生名单。
_SURNAMES = set(
    "赵钱孙李周吴郑王冯陈褚卫蒋沈韩杨朱秦尤许何吕施张孔曹严华金魏陶姜"
    "戚谢邹喻柏水窦章云苏潘葛奚范彭郎鲁韦昌马苗凤花方俞任袁柳鲍史唐"
    "费廉岑薛雷贺倪汤滕殷罗毕郝邬安常乐于时傅皮卞齐康伍余元卜顾孟平"
    "黄和穆萧尹姚邵湛汪祁毛禹狄米贝明臧计伏成戴谈宋茅庞熊纪舒屈项祝"
    "董梁杜阮蓝闵席季麻强贾路娄危江童颜郭梅盛林刁钟徐邱骆高夏蔡田樊"
    "胡凌霍虞万支柯昝管卢莫经房裘缪干解应宗丁宣贲邓郁单杭洪包诸左石"
    "崔吉钮龚程嵇邢滑裴陆荣翁荀羊於惠甄曲家封芮羿储靳汲邴糜松井段富"
    "巫乌焦巴弓牧隗山谷车侯宓蓬全郗班仰秋仲伊宫宁仇栾暴甘钭厉戎祖武"
    "符刘景詹束龙叶幸司韶郜黎蓟薄印宿白怀蒲邰从鄂索咸籍赖卓蔺屠蒙池"
    "乔阴胥能苍双闻莘党翟谭贡劳逄姬申扶堵冉宰郦雍却璩桑桂濮牛寿通边"
    "扈燕冀郏浦尚农温别庄晏柴瞿阎充慕连茹习宦艾鱼容向古易慎戈廖庾终"
    "暨居衡步都耿满弘匡国文寇广禄阙东欧殳沃利蔚越夔隆师巩厍聂晁勾敖"
    "融冷訾辛阚那简饶空曾毋沙乜养鞠须丰巢关蒯相查后荆红游竺权逯盖益"
    "桓公"
)
_COMPOUND_SURNAMES = (
    "欧阳",
    "司马",
    "上官",
    "诸葛",
    "东方",
    "皇甫",
    "尉迟",
    "公孙",
    "慕容",
    "司徒",
    "司空",
    "夏侯",
    "令狐",
    "长孙",
    "宇文",
)

_CLAUSE_SPLIT = re.compile(r"[，。！？；、,.!?;：:\n]+")
_LEADING_FILLER = re.compile(
    r"^(?:好的|好|嗯|啊|哎|诶|来|那|还有|最后一个|下一个|接下来|下面|"
    r"第[一二三四五六七八九十百0-9]+(?:题|个|道|位)?)+"
)
_TRAILING_FILLER = re.compile(r"(?:啊|呀|呢|吧|哦|噢|哈)+$")

# 形似姓氏开头、但在课堂里通常不是人名的短词。宁可漏映射，也不扩大误报。
_NON_NAME_WORDS = {
    "他们",
    "她们",
    "我们",
    "你们",
    "咱们",
    "大家",
    "同学",
    "同学们",
    "老师",
    "同学们好",
    "老师好",
    "同学们",
    "第一",
    "第二",
    "第三",
    "第四",
    "第五",
    "下一",
    "这一",
    "那一",
    "这个",
    "那个",
    "这些",
    "那些",
    "这样",
    "那样",
    "什么",
    "怎么",
    "为什么",
    "多少",
    "哪里",
    "哪个",
    "可以",
    "应该",
    "然后",
    "现在",
    "刚才",
    "一起",
    "再来",
    "还是",
    "就是",
    "所以",
    "因为",
    "但是",
    "如果",
    "已经",
    "没有",
    "知道",
    "明白",
    "听懂",
    "回答",
    "问题",
    "题目",
    "算式",
    "乘法",
    "加法",
    "减法",
    "除法",
    "分配",
    "交换",
    "结合",
    "字母",
    "数字",
    "时候",
    "地方",
    "东西",
    "起来",
    "坐下",
    "请坐",
    "上课",
    "下课",
    "高一点",
    "低一点",
    "多一点",
    "少一点",
    "快一点",
    "慢一点",
    "高年级",
    "高兴",
    "高度",
    "高手",
    "周围",
    "周末",
    "方向",
    "方法",
    "方面",
    "马上",
    "于是",
    "时间",
    "程度",
    "程序",
    "任务",
    "任何",
    "何时",
    "何况",
    "何必",
    "白天",
    "白菜",
    "石头",
    "金色",
    "金牌",
    "叶子",
    "片段",
    "文章",
    "严厉",
    "钱包",
    "孙子",
    "江湖",
    "和平",
    "能力",
    "从前",
    "向前",
    "相同",
    "都是",
    "车站",
    "干什么",
    "解决",
}
_NON_NAME_SUFFIXES = ("老师",)
_PERSON_SUFFIXES = ("同学", "先生", "女士")
# 超过 30 秒的 ASR 片段通常混合讲解、提问、点名和课堂事务，
# 不能因为其中出现一个人名就把整段判成“点名单个学生”。
MAX_ADDRESS_SEGMENT_MS = 30_000
_GROUP_MARKERS = (
    "大家",
    "同学们",
    "全班",
    "你们",
    "我们一起",
    "我们一起来",
    "一起说",
    "一起来说",
    "一起读",
    "齐读",
)


def _clean_clause(clause: str) -> str:
    token = _LEADING_FILLER.sub("", clause.strip())
    token = _TRAILING_FILLER.sub("", token)
    return token.strip()


def _is_person_name(token: str) -> bool:
    if not token or any(token.endswith(suffix) for suffix in _NON_NAME_SUFFIXES):
        return False
    if token in _NON_NAME_WORDS:
        return False

    base = token
    has_person_suffix = False
    for suffix in _PERSON_SUFFIXES:
        if base.endswith(suffix):
            base = base[: -len(suffix)]
            has_person_suffix = True
            break

    if not base or base in _NON_NAME_WORDS:
        return False
    if len(base) == 1:
        return has_person_suffix and base in _SURNAMES
    if base[:2] in _COMPOUND_SURNAMES:
        return 3 <= len(base) <= 4
    return 2 <= len(base) <= 3 and base[0] in _SURNAMES


def _name_clauses(text: str) -> List[str]:
    names: List[str] = []
    for clause in _CLAUSE_SPLIT.split(text or ""):
        token = _clean_clause(clause)
        if _is_person_name(token):
            names.append(token)
    return names


_NAMED_RESPONSE = re.compile(r"我请[^，。！？；、,.!?;：:\n]{1,6}你来")


def mentions_named_response(text: str) -> bool:
    """是否出现“我请某某你来读/说/回答”这种明确的单个学生应答。"""
    normalized = "".join((text or "").split())
    return bool(_NAMED_RESPONSE.search(normalized))


def mentions_individual_address(text: str) -> bool:
    """文本中是否出现独立的人名子句；不判断它是否属于作答邀请。"""
    return bool(_name_clauses(text)) or mentions_named_response(text)


_TRAILING_NAME_PREFIX = ("好", "嗯", "啊", "哎", "来", "请", "个", "位")


def mentions_trailing_individual(text: str) -> bool:
    """文本末尾是否是“好/第二个 + 人名”这种 ASR 粘连的点名。

    只用于历史继承：当前句自己的邀请类型仍走 ``mentions_individual_address``，
    避免把普通名词误当成点名。
    """
    clauses = [item for item in _CLAUSE_SPLIT.split(text or "") if item.strip()]
    if not clauses:
        return False
    clause = _clean_clause(clauses[-1])
    for length in (4, 3, 2):
        if len(clause) <= length:
            continue
        suffix = clause[-length:]
        if not _is_person_name(suffix):
            continue
        prefix = clause[:-length]
        if prefix and prefix[-1] in _TRAILING_NAME_PREFIX:
            return True
    return False


def mentions_group_address(text: str) -> bool:
    """当前句是否明确面向全班；用于阻止把上一名学生的类型继承到全班问题。"""
    normalized = "".join((text or "").split())
    return any(marker in normalized for marker in _GROUP_MARKERS)


_INDIVIDUAL_CUES = ("你来说", "你说", "请你来")


def _individual_cue_count(text: str) -> int:
    normalized = "".join((text or "").split())
    return sum(normalized.count(cue) for cue in _INDIVIDUAL_CUES)


def trim_history_at_group(texts: Sequence[str]) -> List[str]:
    """群体指令会重置点名继承：教师转向全班后，旧名字不再代表当前回答者。"""
    kept: List[str] = []
    for text in texts:
        if mentions_group_address(text):
            kept = [text]
        else:
            kept.append(text)
    return kept


def is_individual_name_only(text: str) -> bool:
    """整段是否只是在点名，如“嗯，魏云清。”或“好最后一个李先生。”。

    这个更严格的判断用于事件层回写：只有教师单独点名时，才把当前开放事件的
    未指定类型改成站立；像“夏天，快回来”这种带事务指令的片段不触发。
    """
    meaningful: List[str] = []
    for clause in _CLAUSE_SPLIT.split(text or ""):
        token = _clean_clause(clause)
        if not token:
            continue
        meaningful.append(token)
    return bool(meaningful) and all(_is_person_name(token) for token in meaningful)


def replace_unspecified_with_stand(intent_types: Iterable[str]) -> Tuple[str, ...]:
    """保留其他标签，只把未指定动作替换为站立作答。"""
    result: List[str] = []
    for intent_type in intent_types:
        mapped = (
            INTENT_STAND_ANSWER
            if intent_type == INTENT_ANSWER_UNSPECIFIED
            else intent_type
        )
        if mapped not in result:
            result.append(mapped)
    return tuple(result)


def apply_individual_address_policy(
    intent_types: Sequence[str],
    text: str,
    history_texts: Sequence[str] = (),
    current_duration_ms: int | None = None,
) -> Tuple[str, ...]:
    """对已判定为作答邀请的类型应用 D-016 点名策略。

    只有当前类型含 `invite_answer_unspecified` 时才替换；显式举手、显式起立
    保持不变。历史文本用于同一被点名学生的后续追问，调用方只应传入时间窗口内
    的片段。
    """
    if INTENT_ANSWER_UNSPECIFIED not in intent_types:
        return tuple(intent_types)
    if current_duration_ms is not None and current_duration_ms > MAX_ADDRESS_SEGMENT_MS:
        return tuple(intent_types)
    # 同一片段里连续出现两次“你来说/你说”，说明教师在依次叫多名学生，
    # 不能沿用上一名学生的点名继承，否则会把多人齐答误标为站立。
    if _individual_cue_count(text) >= 2:
        return tuple(intent_types)
    current_addressed = mentions_individual_address(text)
    addressed = current_addressed or (
        not mentions_group_address(text)
        and any(
            mentions_individual_address(item)
            or mentions_trailing_individual(item)
            for item in history_texts
        )
    )
    if not addressed:
        return tuple(intent_types)
    return replace_unspecified_with_stand(intent_types)

