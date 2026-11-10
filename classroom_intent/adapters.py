from __future__ import annotations

import hashlib
import json
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Dict, Iterable, List, Mapping, Optional, Sequence
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from .asr import (
    AsrConfig,
    AsrError,
    AsrStreamSession,
    PacketSource,
    StreamPacer,
    TicketProvider,
    Transport,
    load_env_file,
)
from .models import (
    ACTION_CANDIDATE,
    ACTION_CLOSE,
    ACTION_NONE,
    AnalysisDecision,
    TranscriptSegment,
)


@dataclass(frozen=True)
class FakeCourseFixture:
    course_id: str
    source_path: str
    source_sha256: str
    audio_duration_ms: int
    segments: Sequence[TranscriptSegment]
    decisions: Dict[str, AnalysisDecision]


def load_fake_fixture(path: Path) -> FakeCourseFixture:
    path = Path(path)
    with path.open("r", encoding="utf-8") as handle:
        raw = json.load(handle)

    course_id = str(raw["course_id"])
    audio_duration_ms = int(raw["audio_duration_ms"])
    if audio_duration_ms <= 0:
        raise ValueError("audio_duration_ms 必须为正数")

    segments: List[TranscriptSegment] = []
    decisions: Dict[str, AnalysisDecision] = {}
    for item in raw.get("segments", []):
        segment = TranscriptSegment(
            course_id=course_id,
            voice_id=str(item.get("voice_id", "fixture-voice")),
            index=int(item["index"]),
            start_ms=int(item["start_ms"]),
            end_ms=int(item["end_ms"]),
            text=str(item["text"]),
            stable=bool(item.get("stable", True)),
            final=bool(item.get("final", False)),
        )
        decision_raw = item.get("decision", {"action": ACTION_NONE})
        raw_intent_types = decision_raw.get("intent_types") or []
        if isinstance(raw_intent_types, str):
            raw_intent_types = [raw_intent_types]
        decision = AnalysisDecision(
            action=str(decision_raw.get("action", ACTION_NONE)),
            intent_types=tuple(str(item) for item in raw_intent_types),
            intent_type=(
                str(decision_raw["intent_type"])
                if decision_raw.get("intent_type") is not None
                else None
            ),
            confidence=float(decision_raw.get("confidence", 0.0)),
            close_reason=(
                str(decision_raw["close_reason"])
                if decision_raw.get("close_reason") is not None
                else None
            ),
            close_at_ms=(
                int(decision_raw["close_at_ms"])
                if decision_raw.get("close_at_ms") is not None
                else None
            ),
        )
        repeat = int(item.get("repeat", 1))
        if repeat < 1:
            raise ValueError("repeat 必须大于等于 1")
        for _ in range(repeat):
            segments.append(segment)
        decisions[segment.segment_id] = decision

    byte_value = path.read_bytes()
    source_sha256 = hashlib.sha256(byte_value).hexdigest()
    return FakeCourseFixture(
        course_id=course_id,
        source_path=str(path),
        source_sha256=source_sha256,
        audio_duration_ms=audio_duration_ms,
        segments=tuple(segments),
        decisions=decisions,
    )


class FakeAsrAdapter:
    def __init__(self, fixture: FakeCourseFixture) -> None:
        self.fixture = fixture

    def iter_segments(self) -> Iterable[TranscriptSegment]:
        return iter(self.fixture.segments)


class FakeIntentAnalyzer:
    def __init__(self, fixture: FakeCourseFixture) -> None:
        self.fixture = fixture

    def analyze(
        self, segment: TranscriptSegment, history: Sequence[TranscriptSegment]
    ) -> AnalysisDecision:
        return self.fixture.decisions.get(segment.segment_id, AnalysisDecision())


class WebSocketTransport:
    """websockets 同步客户端；未安装时给出可执行的安装提示。"""

    def __init__(self, url: str, headers: Optional[Mapping[str, str]] = None, open_timeout: float = 10.0) -> None:
        try:
            from websockets.sync.client import connect
        except ImportError as exc:  # pragma: no cover - 依赖未装时才会走到
            raise AsrError("真实 ASR 需要 websockets：python3 -m pip install websockets") from exc
        self._conn = connect(url, additional_headers=dict(headers or {}), open_timeout=open_timeout)

    def send(self, data: bytes) -> None:
        try:
            self._conn.send(data)
        except Exception as exc:
            raise ConnectionError(f"WebSocket 发送失败：{exc}") from exc

    def send_text(self, text: str) -> None:
        try:
            self._conn.send(text)
        except Exception as exc:
            raise ConnectionError(f"WebSocket 发送失败：{exc}") from exc

    def recv(self, timeout: float) -> Optional[str]:
        try:
            return self._conn.recv(timeout=timeout)
        except TimeoutError:
            return None
        except Exception as exc:
            raise ConnectionError(f"WebSocket 接收失败：{exc}") from exc

    def close(self) -> None:
        self._conn.close()


def build_ws_url(config: AsrConfig, ticket: str, app_id: str, user_id: str) -> str:
    """把 ticket 与识别参数拼到 WS 地址上。

    参数命名依据 `docs/需求原始材料/ASR接口摘要-2025-05-26.md`：握手 query 一律
    snake_case（`app_id` / `user_id` / `ticket` / `engine_model_type` /
    `voice_format` / `model_type` / `sample_rate`）。注意响应 JSON 是 camelCase
    （`voiceText` / `startTime` / `finalFlag` / `sliceType`），不要与 query 混用。
    """
    parts = urlsplit(config.ws_url)
    query = dict(parse_qsl(parts.query, keep_blank_values=True))
    query.update(
        {
            "ticket": ticket,
            "app_id": app_id,
            "user_id": user_id,
            "model_type": config.model_type,
            "engine_model_type": config.engine_model_type,
            "voice_format": config.voice_format,
            "sample_rate": str(config.sample_rate),
        }
    )
    query = {key: value for key, value in query.items() if value not in ("", None)}
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), parts.fragment))


class SeewoAsrAdapter:
    """指定 ASR 的流式 adapter，实现 iter_segments()。"""

    def __init__(
        self,
        course_id: str,
        config: AsrConfig,
        packets: PacketSource,
        ticket_provider: TicketProvider,
        env: Optional[Mapping[str, str]] = None,
        transport_factory: Optional[Callable[[str, AsrConfig], Transport]] = None,
        pacer: Optional[StreamPacer] = None,
    ) -> None:
        self.course_id = course_id
        self.config = config
        self.packets = packets
        self.ticket_provider = ticket_provider
        self.env = dict(env or {})
        self.transport_factory = transport_factory or self._default_transport
        self.pacer = pacer
        self.connection_count = 0
        self.reconnect_count = 0

    def _on_connection(self) -> None:
        self.connection_count += 1
        self.reconnect_count = max(0, self.connection_count - 1)

    def _default_transport(self, ticket: str, config: AsrConfig) -> Transport:
        app_id = str(self.env.get("SEEWO_APP_ID", "")).strip()
        user_id = str(self.env.get("SEEWO_USER_ID", "")).strip()
        if not config.ws_url or not app_id or not user_id:
            raise AsrError("SEEWO_ASR_WS_URL / SEEWO_APP_ID / SEEWO_USER_ID 未配置")
        return WebSocketTransport(build_ws_url(config, ticket, app_id, user_id))

    def iter_segments(self) -> Iterable[TranscriptSegment]:
        session = AsrStreamSession(
            course_id=self.course_id,
            config=self.config,
            tickets=self.ticket_provider,
            transport_factory=self.transport_factory,
            packets=self.packets,
            pacer=self.pacer,
            on_connection=self._on_connection,
        )
        return session.run()


def make_asr_adapter(
    course_id: str,
    packets: PacketSource,
    env: Optional[Mapping[str, str]] = None,
    transport_factory: Optional[Callable[[str, AsrConfig], Transport]] = None,
) -> SeewoAsrAdapter:
    """从 .env 构造 ASR adapter；ticket 一律走 helper。"""
    resolved = dict(env or load_env_file())
    config = AsrConfig.from_env(resolved)
    helper = str(resolved.get("SEEWO_TICKET_HELPER", "")).strip()
    if not helper:
        helper = f'"{sys.executable}" "{Path(__file__).resolve().parent.parent / "scripts" / "get_ticket.py"}"'
    return SeewoAsrAdapter(
        course_id=course_id,
        config=config,
        packets=packets,
        ticket_provider=TicketProvider(helper),
        env=resolved,
        transport_factory=transport_factory,
    )
