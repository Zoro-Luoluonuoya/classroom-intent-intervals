"""希沃开放平台 NLP 意图分析：accessToken、窗口 Prompt、SQLite 缓存。

设计边界：
- 不引入外部 LLM key；accessToken 由 appId + appSecret 换取，2 小时有效。
- 规则先筛，只有规则认为可能是互动邀请的片段才调用模型。
- 每次带最近一段上下文（默认 20 秒），结果按模型、Prompt 版本和窗口文本缓存。
- 模型失败时回退到规则结论并记录 degraded，不静默丢弃片段。
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Dict, List, Mapping, Optional, Sequence, Tuple

from .addressing import (
    MAX_ADDRESS_SEGMENT_MS,
    apply_individual_address_policy,
    trim_history_at_group,
)
from .models import (
    ACTION_CANDIDATE,
    ACTION_NONE,
    INTENT_TYPES,
    AnalysisDecision,
    TranscriptSegment,
)
from .postfilter import refine_decision
from .rules import (
    analyze_text,
    is_non_target_short,
    is_strong_rule_invitation,
    should_consult_model,
)

DEFAULT_AUTH_HOST = "https://openapi.seewo.com"
TOKEN_PATH = "/api/v1/token/access"
DEFAULT_PROVIDER = "platform"
DEFAULT_MODEL = "OPENAI_GPT_35"
DEFAULT_FALLBACK_MODEL = "OPENAI_GPT_4"
DEFAULT_GATEWAY_MODEL = "doubao-seed-2-0-lite-260428"
DEFAULT_INPUT_PRICE_PER_MTOK = 0.48
DEFAULT_OUTPUT_PRICE_PER_MTOK = 2.88
DEFAULT_CACHE_READ_PRICE_PER_MTOK = 0.12
DEFAULT_PROMPT_VERSION = "nlp-intent-v3"
DEFAULT_WINDOW_MS = 20_000
DEFAULT_MAX_TOKENS = 300
TOKEN_REFRESH_MARGIN_S = 300

SYSTEM_PROMPT_V3 = """你是课堂互动意图分类器。输入是课堂 ASR 的一个时间窗口，可能混合教师讲课、教师提问、学生回答和纪律管理。请逐句扫描窗口，判断教师是否发起过教学问答互动。

目标类型（intent_types 只能使用这些值）：
- invite_hand_raise：明确邀请学生举手，如“会的同学请举手回答”
- invite_stand_answer：明确要求学生起立作答，如“请起立回答”
- invite_answer_unspecified：邀请学生作答/读/说，但没有指定举手或起立，如“谁来回答”“你来说”“谁会读这个词”“说说你的想法”

判定规则：
1. 只要窗口内教师话语中有任何一句明确邀请学生作答，就输出对应类型；不要因为后面紧接学生回答、教师继续讲解或教师自己补话而否定前面的邀请。
2. “谁会读这个词”“先来读一读”“你来说”“谁来说说”属于 invite_answer_unspecified。
3. “一起读”“跟我读”“预备走”属于全班朗读或教学指令，不算作答邀请。
4. 点名后追问属于作答邀请，例如“王一翔，我问你，你的 4+2 算的是什么？”“严文俊，对还是不对？”“陈卓林，你 103×6 能口算出来吗？”，输出 invite_answer_unspecified。
5. “对还是不对”“是不是”“有没有”“可不可以”“能口算出来吗”等核实性追问，如果教师在等待学生回应（点名、面向全班、停顿后继续追问），算 invite_answer_unspecified；如果明确是教师自问自答或仅用于讲解衔接，不算。
6. “听清楚了吗”“明白了吗”只是教学确认，不是作答邀请；除非同一句同时点名或明确邀请学生回答。
7. 复合指令可多标签，如“请起立并举手回答”同时输出起立和举手。
8. 没有动作词时不得补猜举手或起立，只能输出 invite_answer_unspecified。
9. 纯讲解、自问自答、纪律管理、上厕所/设备/听不清/问候/拿物品/调座位，输出空。
10. 只输出 JSON 对象，不要 Markdown 围栏，不要解释文字。

输出格式：
{"intent_types": ["invite_hand_raise"], "confidence": 0.92, "reason": "简短依据"}
没有目标意图时输出：
{"intent_types": [], "confidence": 0.0, "reason": "讲解/纪律/非作答邀请"}
"""

SYSTEM_PROMPT_V4 = """你是课堂互动意图分类器。输入是课堂 ASR 的一个时间窗口，可能混合教师讲课、教师提问、学生回答和纪律管理。请逐句扫描窗口，判断教师是否发起过教学问答互动。

目标类型（intent_types 只能使用这些值）：
- invite_hand_raise：明确邀请学生举手，如“会的同学请举手回答”
- invite_stand_answer：明确要求学生起立作答，如“请起立回答”
- invite_answer_unspecified：邀请学生作答/读/说，但没有指定举手或起立，如“谁来回答”“你来说”“谁会读这个词”“说说你的想法”

判定规则：
1. 只要窗口内教师话语中有任何一句明确邀请学生作答，就输出对应类型；不要因为后面紧接学生回答、学生齐答、教师继续讲解或教师自己补话而否定前面的邀请。
2. “谁会读这个词”“先来读一读”“你来说”“谁来说说”属于 invite_answer_unspecified。
3. “一起读”“跟我读”“预备走”属于全班朗读或教学指令，不算作答邀请。
4. 点名后追问属于作答邀请，例如“王一翔，我问你，你的 4+2 算的是什么？”“严文俊，对还是不对？”“陈卓林，你 103×6 能口算出来吗？”，输出 invite_answer_unspecified。
5. “对还是不对”“是不是”“有没有”“可不可以”“能口算出来吗”等核实性追问，如果教师在等待学生回应（点名、面向全班、停顿后继续追问），算 invite_answer_unspecified；如果明确是教师自问自答或仅用于讲解衔接，不算。
6. “听清楚了吗”“明白了吗”只是教学确认，不是作答邀请；除非同一句同时点名或明确邀请学生回答。
7. 复合指令可多标签，如“请起立并举手回答”同时输出起立和举手。
8. 没有动作词时不得补猜举手或起立，只能输出 invite_answer_unspecified。
9. 纯讲解、纪律管理、上厕所/设备/听不清/问候/拿物品/调座位，输出空。
10. 自问自答不算：教师提问后自己给出答案、继续演算或直接解释，例如“等于多少？……等于 150”“对吧？好，我们把它算出来”，输出空；但后面如果是学生回答、学生齐答或点名后学生开口，前面的邀请仍然算。
11. “对吧/是吗/可以吧/扎实一点吗”等句末附和、评价、寒暄，不单独算邀请；必须有明确问题内容（什么/怎么/为什么/多少/哪/谁）或作答对象。
12. ASR 可能把教师和学生的话混在同一片段；不要仅因为片段里出现学生答案，就否定前面的教师提问。
13. 只输出 JSON 对象，不要 Markdown 围栏，不要解释文字。

输出格式：
{"intent_types": ["invite_hand_raise"], "confidence": 0.92, "reason": "简短依据"}
没有目标意图时输出：
{"intent_types": [], "confidence": 0.0, "reason": "讲解/纪律/非作答邀请"}
"""

SYSTEM_PROMPT = SYSTEM_PROMPT_V4

PROMPT_BY_VERSION = {
    "nlp-intent-v3": SYSTEM_PROMPT_V3,
    "nlp-intent-v4": SYSTEM_PROMPT_V4,
}

REFINE_PROMPT = """你是二遍判定器。输入仍是课堂 ASR 时间窗口，请判断最后一个片段（target）中教师是否发起并保留了面向学生的作答机会。ASR 会把教师和学生的话混在同一段里，不能只因为后文出现解释、答案、纪律或任务安排就否定前面的互动。

判为 yes（任一即可）：
1. 有点名、“你/大家/同学/谁来/请”等明确作答对象；
2. 有需要学生补全的问题，如“什么/怎么/为什么/多少/哪/哪些/谁/对不对/有没有/可以吗”；
3. 教师明确要求学生说、读、写、算、回答、判断。
4. 教师问题后出现学生短答、齐答或复述，如“对/是的/有/没有/300/可以”等；即使只是很短一句，也算学生已回应；
5. 长片段中至少有一次“教师提问 + 学生回应”，后文即使转入纪律、作业或下一题，仍判 yes。

判为 no：
- 教师提问后没有任何学生回应，紧接着由教师自己解释、演算或给出答案；
- 整段只有齐读、齐说、复述定义、全班朗读；
- 只有仪式性确认且没有作答对象或学生回应；
- 整段只有纪律管理、设备/上厕所/问候/拿物品/调座位、任务布置。

只输出 JSON，不要 Markdown：
{"intent_types": ["invite_answer_unspecified"], "confidence": 0.8, "reason": "简短依据"}
或
{"intent_types": [], "confidence": 0.0, "reason": "无学生回应/纯事务"}"""



class NlpError(RuntimeError):
    pass


class NlpAuthError(NlpError):
    pass


class NlpParseError(NlpError):
    pass


def _code_ok(value: object) -> bool:
    return str(value).strip() in ("0", "200")


def strip_json_fence(text: str) -> str:
    value = (text or "").strip()
    if value.startswith("```"):
        lines = value.splitlines()
        if lines and lines[0].strip().startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip().startswith("```"):
            lines = lines[:-1]
        value = "\n".join(lines).strip()
    start = value.find("{")
    end = value.rfind("}")
    if start != -1 and end != -1 and end > start:
        value = value[start : end + 1]
    return value


@dataclass
class NlpUsage:
    input_tokens: int = 0
    output_tokens: int = 0
    total_tokens: int = 0
    cached_input_tokens: int = 0
    reasoning_tokens: int = 0


def estimate_nlp_cost(
    usage: NlpUsage,
    input_price_per_mtok: float,
    output_price_per_mtok: float,
    cache_read_price_per_mtok: float,
) -> float:
    """按网关公开单价折算一次调用费用；缓存命中输入单独计价。"""
    cached = max(0, min(usage.input_tokens, usage.cached_input_tokens))
    uncached = max(0, usage.input_tokens - cached)
    return (
        uncached * input_price_per_mtok
        + cached * cache_read_price_per_mtok
        + usage.output_tokens * output_price_per_mtok
    ) / 1_000_000.0


@dataclass
class NlpDecision:
    intent_types: Tuple[str, ...]
    confidence: float
    reason: str = ""

    def to_analysis(self) -> AnalysisDecision:
        if not self.intent_types:
            return AnalysisDecision(action=ACTION_NONE)
        return AnalysisDecision(
            action=ACTION_CANDIDATE,
            intent_types=self.intent_types,
            confidence=max(0.0, min(1.0, self.confidence)),
        )


class PlatformAuth:
    """appId + appSecret 换 accessToken；进程内缓存，提前 5 分钟刷新。"""

    def __init__(
        self,
        app_id: str,
        app_secret: str,
        auth_host: str = DEFAULT_AUTH_HOST,
        user_id: str = "",
        timeout: float = 15.0,
        post: Optional[Callable[[str, Mapping[str, str], bytes, float], bytes]] = None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        if not app_id or not app_secret:
            raise NlpAuthError("SEEWO_APP_ID / SEEWO_APP_SECRET 未配置")
        self.app_id = app_id
        self.app_secret = app_secret
        self.auth_host = auth_host.rstrip("/")
        self.user_id = user_id
        self.timeout = timeout
        self._post = post or _http_post
        self._clock = clock
        self._token = ""
        self._expires_at = 0.0
        self._lock = threading.Lock()

    def get_token(self, force: bool = False) -> str:
        with self._lock:
            now = self._clock()
            if not force and self._token and now < self._expires_at:
                return self._token
            timestamp = str(int(now * 1000))
            signing = (
                f"appId={self.app_id}&appSecret={self.app_secret}"
                f"&timestamp={timestamp}"
            )
            sign = hashlib.md5(signing.encode("utf-8")).hexdigest()
            headers = {
                "x-open-sign": sign,
                "x-open-timestamp": timestamp,
                "x-open-appId": self.app_id,
                "x-open-grantType": "authorization",
                "Content-Type": "application/json",
            }
            try:
                raw = self._post(
                    self.auth_host + TOKEN_PATH, headers, b"", self.timeout
                )
                payload = json.loads(raw.decode("utf-8"))
            except Exception as exc:
                raise NlpAuthError(f"获取 accessToken 失败：{exc}") from exc
            if not _code_ok(payload.get("code")):
                raise NlpAuthError(
                    f"获取 accessToken 失败：code={payload.get('code')} "
                    f"msg={payload.get('message') or payload.get('errorMsg')}"
                )
            body = payload.get("body") or {}
            token = str(body.get("accessToken") or "")
            if not token:
                raise NlpAuthError("获取 accessToken 失败：响应缺少 body.accessToken")
            expire_at = body.get("expireAt")
            if isinstance(expire_at, (int, float)) and expire_at > 0:
                expires = float(expire_at) / 1000.0
            else:
                expires = now + float(body.get("expireTime") or 7200)
            self._token = token
            self._expires_at = expires - TOKEN_REFRESH_MARGIN_S
            return token


def _http_post(url: str, headers: Mapping[str, str], body: bytes, timeout: float) -> bytes:
    request = urllib.request.Request(
        url, data=body, headers=dict(headers), method="POST"
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.read()
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        raise NlpError(f"HTTP {exc.code}: {detail[:300]}") from exc


def _usage_from_raw(usage_raw: Mapping[str, object]) -> NlpUsage:
    prompt_details = usage_raw.get("prompt_tokens_details") or {}
    completion_details = usage_raw.get("completion_tokens_details") or {}
    if not isinstance(prompt_details, Mapping):
        prompt_details = {}
    if not isinstance(completion_details, Mapping):
        completion_details = {}
    input_tokens = int(usage_raw.get("input") or usage_raw.get("prompt_tokens") or 0)
    output_tokens = int(
        usage_raw.get("output") or usage_raw.get("completion_tokens") or 0
    )
    return NlpUsage(
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        total_tokens=int(usage_raw.get("total") or usage_raw.get("total_tokens") or 0),
        cached_input_tokens=int(
            prompt_details.get("cached_tokens")
            or usage_raw.get("cached_input_tokens")
            or 0
        ),
        reasoning_tokens=int(completion_details.get("reasoning_tokens") or 0),
    )


class PlatformNlpClient:
    """POST /api/v1/nlp/chat/completion，解析 choices[0].message.content。"""

    def __init__(
        self,
        base_url: str,
        auth: PlatformAuth,
        app_id: str,
        user_id: str,
        timeout: float = 30.0,
        post: Optional[Callable[[str, Mapping[str, str], bytes, float], bytes]] = None,
    ) -> None:
        self.base_url = base_url
        self.auth = auth
        self.app_id = app_id
        self.user_id = user_id
        self.timeout = timeout
        self._post = post or _http_post

    def complete(
        self,
        model: str,
        messages: Sequence[Mapping[str, str]],
        max_tokens: int = DEFAULT_MAX_TOKENS,
        res_size: int = 1,
    ) -> Tuple[dict, NlpUsage]:
        token = self.auth.get_token()
        body = json.dumps(
            {
                "model": model,
                "user": self.user_id or "classroom-intent",
                "messages": list(messages),
                "max_tokens": max_tokens,
                "res_size": res_size,
            },
            ensure_ascii=False,
        ).encode("utf-8")
        headers = {
            "x-open-appId": self.app_id,
            "x-open-accessToken": token,
            "x-open-userId": self.user_id or "classroom-intent",
            "Content-Type": "application/json",
        }
        raw = self._post(self.base_url, headers, body, self.timeout)
        try:
            payload = json.loads(raw.decode("utf-8"))
        except json.JSONDecodeError as exc:
            raise NlpParseError(f"NLP 响应不是 JSON：{raw[:200]!r}") from exc
        if not _code_ok(payload.get("code")):
            raise NlpError(
                f"NLP 调用失败：code={payload.get('code')} "
                f"msg={payload.get('errorMsg') or payload.get('message')}"
            )
        data = payload.get("data") or {}
        choices = data.get("choices") or []
        if not choices:
            raise NlpParseError("NLP 响应缺少 data.choices")
        content = ((choices[0] or {}).get("message") or {}).get("content") or ""
        parsed = parse_decision_payload(content)
        usage_raw = data.get("usage") or {}
        usage = _usage_from_raw(usage_raw)
        return parsed, usage


class OpenAICompatibleNlpClient:
    """OpenAI 兼容网关客户端：Bearer API key + /v1/chat/completions。"""

    def __init__(
        self,
        base_url: str,
        api_key: str,
        timeout: float = 30.0,
        reasoning_effort: str = "",
        post: Optional[Callable[[str, Mapping[str, str], bytes, float], bytes]] = None,
    ) -> None:
        if not api_key:
            raise NlpAuthError("SEEWO_LLM_API_KEY 未配置")
        self.base_url = base_url
        self.api_key = api_key
        self.timeout = timeout
        self.reasoning_effort = reasoning_effort.strip()
        self._post = post or _http_post

    def complete(
        self,
        model: str,
        messages: Sequence[Mapping[str, str]],
        max_tokens: int = DEFAULT_MAX_TOKENS,
        res_size: int = 1,
    ) -> Tuple[dict, NlpUsage]:
        body_obj: Dict[str, object] = {
            "model": model,
            "messages": list(messages),
            "temperature": 0,
            "max_tokens": max_tokens,
        }
        if self.reasoning_effort:
            body_obj["reasoning_effort"] = self.reasoning_effort
        body = json.dumps(body_obj, ensure_ascii=False).encode("utf-8")
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        raw = self._post(self.base_url, headers, body, self.timeout)
        try:
            payload = json.loads(raw.decode("utf-8"))
        except json.JSONDecodeError as exc:
            raise NlpParseError(f"NLP 响应不是 JSON：{raw[:200]!r}") from exc
        if not isinstance(payload, dict):
            raise NlpParseError("NLP 响应必须是 JSON 对象")
        if payload.get("error"):
            error = payload.get("error")
            raise NlpError(f"NLP 调用失败：{json.dumps(error, ensure_ascii=False)[:400]}")
        choices = payload.get("choices") or []
        if not choices:
            raise NlpParseError("NLP 响应缺少 choices")
        content = ((choices[0] or {}).get("message") or {}).get("content") or ""
        parsed = parse_decision_payload(content)
        usage_raw = payload.get("usage") or {}
        if not isinstance(usage_raw, Mapping):
            usage_raw = {}
        return parsed, _usage_from_raw(usage_raw)


def parse_decision_payload(content: str) -> dict:
    cleaned = strip_json_fence(content)
    if not cleaned:
        raise NlpParseError("NLP 输出为空")
    try:
        payload = json.loads(cleaned)
    except json.JSONDecodeError as exc:
        raise NlpParseError(f"NLP 输出不是合法 JSON：{cleaned[:200]!r}") from exc
    if not isinstance(payload, dict):
        raise NlpParseError("NLP 输出必须是 JSON 对象")
    if isinstance(payload.get("decision"), dict):
        payload = payload["decision"]
    return payload


def decision_from_payload(payload: Mapping[str, object]) -> NlpDecision:
    raw_types = payload.get("intent_types") or payload.get("intents") or []
    if isinstance(raw_types, str):
        raw_types = [raw_types]
    types: List[str] = []
    if isinstance(raw_types, (list, tuple)):
        for item in raw_types:
            value = str(item).strip()
            if value in INTENT_TYPES and value not in types:
                types.append(value)
    try:
        confidence = float(payload.get("confidence") or 0.0)
    except (TypeError, ValueError):
        confidence = 0.0
    return NlpDecision(
        intent_types=tuple(types),
        confidence=max(0.0, min(1.0, confidence)),
        reason=str(payload.get("reason") or ""),
    )


class NlpCache:
    """按窗口指纹缓存模型结论；跨进程可复用。"""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(str(self.path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA busy_timeout=5000")
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute(
            """
            CREATE TABLE IF NOT EXISTS nlp_cache (
                cache_key TEXT PRIMARY KEY,
                model TEXT NOT NULL,
                payload_json TEXT NOT NULL,
                input_tokens INTEGER NOT NULL DEFAULT 0,
                output_tokens INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL
            )
            """
        )
        self._conn.commit()

    def get(self, key: str) -> Optional[dict]:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM nlp_cache WHERE cache_key = ?", (key,)
            ).fetchone()
        if row is None:
            return None
        return {
            "model": row["model"],
            "payload": json.loads(row["payload_json"]),
            "input_tokens": int(row["input_tokens"] or 0),
            "output_tokens": int(row["output_tokens"] or 0),
        }

    def put(self, key: str, model: str, payload: dict, usage: NlpUsage) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT OR REPLACE INTO nlp_cache("
                "cache_key, model, payload_json, input_tokens, output_tokens, created_at"
                ") VALUES (?, ?, ?, ?, ?, datetime('now'))",
                (
                    key,
                    model,
                    json.dumps(payload, ensure_ascii=False),
                    usage.input_tokens,
                    usage.output_tokens,
                ),
            )
            self._conn.commit()

    def close(self) -> None:
        self._conn.close()


def build_window(
    history: Sequence[TranscriptSegment],
    segment: TranscriptSegment,
    window_ms: int = DEFAULT_WINDOW_MS,
    limit: int = 5,
) -> List[dict]:
    start = max(0, segment.end_ms - window_ms)
    items = [
        item
        for item in history
        if item.segment_id != segment.segment_id
        and item.end_ms >= start
        and item.start_ms <= segment.end_ms
    ]
    items.sort(key=lambda item: (item.start_ms, item.end_ms))
    items = items[-max(1, limit - 1) :]
    items.append(segment)
    return [
        {
            "i": index,
            "start_ms": item.start_ms,
            "end_ms": item.end_ms,
            "text": item.text,
            "stable": item.stable,
        }
        for index, item in enumerate(items)
    ]


class PlatformNlpAnalyzer:
    """规则门控 + 窗口 Prompt + 缓存 + 失败回退。"""

    def __init__(
        self,
        client,
        cache: NlpCache,
        model: str = DEFAULT_MODEL,
        fallback_model: str = DEFAULT_FALLBACK_MODEL,
        provider: str = DEFAULT_PROVIDER,
        prompt_version: str = DEFAULT_PROMPT_VERSION,
        window_ms: int = DEFAULT_WINDOW_MS,
        max_tokens: int = DEFAULT_MAX_TOKENS,
        input_price_per_mtok: float = DEFAULT_INPUT_PRICE_PER_MTOK,
        output_price_per_mtok: float = DEFAULT_OUTPUT_PRICE_PER_MTOK,
        cache_read_price_per_mtok: float = DEFAULT_CACHE_READ_PRICE_PER_MTOK,
        gate_version: str = "v3",
        refine_empty: bool = True,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.client = client
        self.cache = cache
        self.model = model
        self.fallback_model = fallback_model
        self.provider = provider
        self.prompt_version = prompt_version
        self.system_prompt = PROMPT_BY_VERSION.get(prompt_version, SYSTEM_PROMPT_V3)
        self.window_ms = window_ms
        self.max_tokens = max_tokens
        self.input_price_per_mtok = input_price_per_mtok
        self.output_price_per_mtok = output_price_per_mtok
        self.cache_read_price_per_mtok = cache_read_price_per_mtok
        if gate_version not in ("v1", "v2", "v3"):
            raise ValueError("gate_version 只支持 v1、v2 或 v3")
        self.gate_version = gate_version
        self.refine_empty = refine_empty
        self._clock = clock
        self._latch: Dict[str, dict] = {}
        self._last_attempt: Dict[str, int] = {}
        self.last_timing: Dict[str, dict] = {}
        self.stats = {
            "calls": 0,
            "cache_hits": 0,
            "cache_misses": 0,
            "latch_hits": 0,
            "throttled": 0,
            "rule_passthrough": 0,
            "gate_hits": 0,
            "post_filtered": 0,
            "addressee_mapped": 0,
            "refine_calls": 0,
            "refine_hits": 0,
            "degraded": 0,
            "input_tokens": 0,
            "output_tokens": 0,
            "cached_input_tokens": 0,
            "reasoning_tokens": 0,
            "cost_cny": 0.0,
            "total_latency_ms": 0,
            "max_latency_ms": 0,
        }

    @classmethod
    def from_env(cls, env: Mapping[str, str]) -> "PlatformNlpAnalyzer":
        app_id = str(env.get("SEEWO_APP_ID", "")).strip()
        app_secret = str(env.get("SEEWO_APP_SECRET", "")).strip()
        user_id = str(env.get("SEEWO_USER_ID", "")).strip()
        base_url = str(env.get("SEEWO_LLM_BASE_URL", "")).strip()
        if not base_url:
            raise NlpError("SEEWO_LLM_BASE_URL 未配置")
        provider = str(env.get("SEEWO_LLM_PROVIDER", "")).strip().lower()
        api_key = str(env.get("SEEWO_LLM_API_KEY", "")).strip()
        if not provider:
            provider = "openai_compatible" if api_key else DEFAULT_PROVIDER
        timeout = float(env.get("SEEWO_LLM_TIMEOUT_S", "30") or 30)
        if provider in ("gateway", "openai", "openai_compatible"):
            provider = "openai_compatible"
            client = OpenAICompatibleNlpClient(
                base_url=base_url,
                api_key=api_key,
                timeout=timeout,
                reasoning_effort=str(
                    env.get("SEEWO_LLM_REASONING_EFFORT", "none") or ""
                ).strip(),
            )
        elif provider == "platform":
            auth = PlatformAuth(
                app_id=app_id,
                app_secret=app_secret,
                auth_host=str(env.get("SEEWO_AUTH_HOST", "")).strip()
                or DEFAULT_AUTH_HOST,
                user_id=user_id,
                timeout=float(env.get("SEEWO_LLM_AUTH_TIMEOUT_S", "15") or 15),
            )
            client = PlatformNlpClient(
                base_url=base_url,
                auth=auth,
                app_id=app_id,
                user_id=user_id,
                timeout=timeout,
            )
        else:
            raise NlpError(f"不支持的 SEEWO_LLM_PROVIDER：{provider}")
        cache_path = Path(
            str(env.get("SEEWO_LLM_CACHE_PATH", "")).strip()
            or Path(__file__).resolve().parent.parent / "data/cache/nlp_cache.sqlite3"
        )
        cache = NlpCache(cache_path)
        model = (
            str(env.get("SEEWO_LLM_MODEL", "")).strip()
            or (
                DEFAULT_GATEWAY_MODEL
                if provider == "openai_compatible"
                else DEFAULT_MODEL
            )
        )
        if "SEEWO_LLM_FALLBACK_MODEL" in env:
            fallback_model = str(env.get("SEEWO_LLM_FALLBACK_MODEL", "")).strip()
        else:
            fallback_model = (
                "" if provider == "openai_compatible" else DEFAULT_FALLBACK_MODEL
            )
        return cls(
            client=client,
            cache=cache,
            model=model,
            fallback_model=fallback_model,
            provider=provider,
            prompt_version=(
                str(env.get("SEEWO_LLM_PROMPT_VERSION", "")).strip()
                or DEFAULT_PROMPT_VERSION
            ),
            window_ms=int(env.get("SEEWO_LLM_WINDOW_MS", "") or DEFAULT_WINDOW_MS),
            max_tokens=int(
                env.get("SEEWO_LLM_MAX_TOKENS", "") or DEFAULT_MAX_TOKENS
            ),
            input_price_per_mtok=float(
                env.get("SEEWO_LLM_INPUT_PRICE_PER_MTOK", "")
                or DEFAULT_INPUT_PRICE_PER_MTOK
            ),
            output_price_per_mtok=float(
                env.get("SEEWO_LLM_OUTPUT_PRICE_PER_MTOK", "")
                or DEFAULT_OUTPUT_PRICE_PER_MTOK
            ),
            cache_read_price_per_mtok=float(
                env.get("SEEWO_LLM_CACHE_READ_PRICE_PER_MTOK", "")
                or DEFAULT_CACHE_READ_PRICE_PER_MTOK
            ),
            gate_version=(
                str(env.get("SEEWO_LLM_GATE_VERSION", "")).strip() or "v3"
            ),
            refine_empty=str(env.get("SEEWO_LLM_REFINE", "1")).strip().lower()
            not in ("0", "false", "no", "off"),
        )

    def _refine_messages(self, window: List[dict]) -> List[dict]:
        user = (
            "窗口片段按时间排序，i 是窗口内序号；target 是最后一个片段。\n"
            + json.dumps(window, ensure_ascii=False, indent=2)
        )
        return [
            {"role": "system", "content": REFINE_PROMPT},
            {"role": "user", "content": user},
        ]

    def _refine(self, segment: TranscriptSegment, window: List[dict]):
        self.stats["refine_calls"] += 1
        key = self._cache_key(f"refine-v2:{self.model}", window)
        cached = self.cache.get(key)
        if cached is not None:
            self.stats["cache_hits"] += 1
            return decision_from_payload(cached["payload"])
        self.stats["cache_misses"] += 1
        try:
            payload, usage, used_model = self._call_model(self._refine_messages(window))
            decision = decision_from_payload(payload)
        except Exception:
            self.stats["degraded"] += 1
            return None
        self.cache.put(key, used_model, payload, usage)
        if decision.intent_types:
            self.stats["refine_hits"] += 1
        return decision

    def _messages(self, window: List[dict]) -> List[dict]:
        user = (
            "窗口片段按时间排序，i 是窗口内序号；请判断最后一个片段（target）的教师意图。\n"
            + json.dumps(
                {"window": window, "target": window[-1]["i"]},
                ensure_ascii=False,
                indent=2,
            )
        )
        return [
            {"role": "system", "content": self.system_prompt},
            {"role": "user", "content": user},
        ]

    def _cache_key(self, model: str, window: List[dict]) -> str:
        raw = json.dumps(
            {
                "model": model,
                "prompt_version": self.prompt_version,
                "window": window,
            },
            ensure_ascii=False,
            sort_keys=True,
        )
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()

    def _call_model(self, messages: List[dict]) -> Tuple[dict, NlpUsage, str]:
        last_error: Optional[Exception] = None
        for model in (self.model, self.fallback_model):
            if not model:
                continue
            started = self._clock()
            try:
                payload, usage = self.client.complete(
                    model=model, messages=messages, max_tokens=self.max_tokens
                )
                elapsed_ms = int((self._clock() - started) * 1000)
                self.stats["calls"] += 1
                self.stats["total_latency_ms"] += elapsed_ms
                self.stats["max_latency_ms"] = max(
                    self.stats["max_latency_ms"], elapsed_ms
                )
                self.stats["input_tokens"] += usage.input_tokens
                self.stats["output_tokens"] += usage.output_tokens
                self.stats["cached_input_tokens"] += usage.cached_input_tokens
                self.stats["reasoning_tokens"] += usage.reasoning_tokens
                self.stats["cost_cny"] += estimate_nlp_cost(
                    usage,
                    self.input_price_per_mtok,
                    self.output_price_per_mtok,
                    self.cache_read_price_per_mtok,
                )
                return payload, usage, model
            except Exception as exc:  # 主模型失败才试 fallback
                last_error = exc
        raise NlpParseError(f"平台 NLP 调用失败：{last_error}")

    def _finalize(
        self,
        segment: TranscriptSegment,
        rule_decision: AnalysisDecision,
        decision,
        history: Sequence[TranscriptSegment],
    ) -> AnalysisDecision:
        if decision.intent_types and is_non_target_short(segment.text):
            self.stats["post_filtered"] += 1
            return refine_decision(segment, AnalysisDecision())
        if (
            not decision.intent_types
            and rule_decision.action == ACTION_CANDIDATE
            and is_strong_rule_invitation(segment.text)
        ):
            return refine_decision(
                segment, self._apply_address_policy(segment, rule_decision, history)
            )
        return refine_decision(
            segment, self._apply_address_policy(segment, decision.to_analysis(), history)
        )

    def _apply_address_policy(
        self,
        segment: TranscriptSegment,
        decision: AnalysisDecision,
        history: Sequence[TranscriptSegment],
    ) -> AnalysisDecision:
        if decision.action != ACTION_CANDIDATE:
            return decision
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
            return decision
        self.stats["addressee_mapped"] += 1
        return AnalysisDecision(
            action=decision.action,
            intent_types=intent_types,
            confidence=decision.confidence,
        )

    def analyze(
        self, segment: TranscriptSegment, history: Sequence[TranscriptSegment]
    ) -> AnalysisDecision:
        started = time.monotonic()
        try:
            return self._analyze(segment, history)
        finally:
            finished = time.monotonic()
            self.last_timing[segment.segment_id] = {
                "started_monotonic": started,
                "finished_monotonic": finished,
                "elapsed_ms": int((finished - started) * 1000),
            }

    def _analyze(
        self, segment: TranscriptSegment, history: Sequence[TranscriptSegment]
    ) -> AnalysisDecision:
        rule_decision = analyze_text(
            segment.text, duration_ms=segment.end_ms - segment.start_ms
        )
        if self.gate_version == "v1":
            consult = rule_decision.action == ACTION_CANDIDATE
        else:
            consult = should_consult_model(segment.text, self.gate_version)
        if not consult:
            self.stats["rule_passthrough"] += 1
            return refine_decision(
                segment, self._apply_address_policy(segment, rule_decision, history)
            )
        self.stats["gate_hits"] += 1

        segment_id = segment.segment_id
        latched = self._latch.get(segment_id)
        if (
            latched is not None
            and not segment.stable
            and tuple(rule_decision.intent_types) == latched["rule_types"]
        ):
            self.stats["latch_hits"] += 1
            return latched["decision"].to_analysis()
        if latched is None and not segment.stable:
            last = self._last_attempt.get(segment_id)
            if last is not None and segment.end_ms - last < 4_000:
                self.stats["throttled"] += 1
                return rule_decision

        window = build_window(history, segment, self.window_ms)
        key = self._cache_key(self.model, window)
        cached = self.cache.get(key)
        if cached is not None:
            self.stats["cache_hits"] += 1
            decision = decision_from_payload(cached["payload"])
        else:
            self.stats["cache_misses"] += 1
            try:
                payload, usage, used_model = self._call_model(self._messages(window))
                decision = decision_from_payload(payload)
            except Exception:
                self.stats["degraded"] += 1
                return refine_decision(segment, rule_decision)
            self._last_attempt[segment_id] = segment.end_ms
            self.cache.put(key, used_model, payload, usage)
            if decision.intent_types:
                self._latch[segment_id] = {
                    "decision": decision,
                    "rule_types": tuple(rule_decision.intent_types),
                }
        if self.refine_empty and not decision.intent_types and segment.stable:
            refined = self._refine(segment, window)
            if refined is not None and refined.intent_types:
                decision = refined
        return self._finalize(segment, rule_decision, decision, history)

    def close(self) -> None:
        self.cache.close()
