"""流式 ASR 客户端：分包节流、稳态过滤、重连与课程收尾。

设计边界：
- 本模块不关心意图分析，只把音频变成带毫秒时间戳的稳定 TranscriptSegment。
- WebSocket 传输通过 Transport 接口隔离；没有凭据时可用 MockTransport 跑通全链路。
- ticket 只通过 helper 命令获取，不在这里实现签名或读取密钥。
"""

from __future__ import annotations

import json
import os
import queue
import shlex
import subprocess
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, Iterable, Iterator, List, Mapping, Optional, Protocol, Sequence, Set

from .models import TranscriptSegment


PACKET_MS_DEFAULT = 200
MAX_BURST_MS = 3_000
GAP_TIMEOUT_MS = 6_000
IDLE_TIMEOUT_MS = 15_000
RESUME_BACKOFF_MS = 2_500
END_TIMEOUT_MS = 15_000


class AsrError(Exception):
    """ASR 会话级错误；调用方应把当前课程标记为 failed/partial。"""


class AsrReconnectError(AsrError):
    """连接级恢复失败，需要回到课程级重跑。"""


class Transport(Protocol):
    def send(self, data: bytes) -> None: ...

    def send_text(self, text: str) -> None: ...

    def recv(self, timeout: float) -> Optional[str]: ...

    def close(self) -> None: ...


@dataclass(frozen=True)
class AsrConfig:
    ws_url: str
    model_type: str
    engine_model_type: str = "COMMON_CHINESE_16K"
    voice_format: str = ""
    sample_rate: int = 16_000
    packet_ms: int = PACKET_MS_DEFAULT
    speed: float = 1.0
    max_burst_ms: int = MAX_BURST_MS
    gap_timeout_ms: int = GAP_TIMEOUT_MS
    idle_timeout_ms: int = IDLE_TIMEOUT_MS
    max_reconnects: int = 3
    end_timeout_ms: int = END_TIMEOUT_MS
    emit_partials: bool = True
    partial_interval_ms: int = 2_000
    partial_min_chars: int = 3

    def __post_init__(self) -> None:
        if self.packet_ms <= 0:
            raise ValueError("packet_ms 必须为正数")
        if not 0 < self.speed <= 3.0:
            raise ValueError("speed 必须在 (0, 3] 之间；3 倍速是协议硬顶")
        if self.sample_rate not in (8_000, 16_000):
            raise ValueError("sample_rate 只支持 8000 或 16000")
        if self.partial_interval_ms < 0:
            raise ValueError("partial_interval_ms 不能为负数")
        if self.partial_min_chars < 1:
            raise ValueError("partial_min_chars 必须大于等于 1")

    @classmethod
    def from_env(cls, env: Mapping[str, str]) -> "AsrConfig":
        def number(key: str, default: float) -> float:
            raw = str(env.get(key, "") or "").strip()
            return float(raw) if raw else default

        def flag(key: str, default: bool) -> bool:
            raw = str(env.get(key, "") or "").strip().lower()
            if not raw:
                return default
            return raw in ("1", "true", "yes", "on")

        return cls(
            ws_url=str(env.get("SEEWO_ASR_WS_URL", "")).strip(),
            model_type=str(env.get("SEEWO_ASR_MODEL_TYPE", "")).strip(),
            engine_model_type=str(env.get("SEEWO_ASR_ENGINE_MODEL_TYPE", "COMMON_CHINESE_16K")).strip()
            or "COMMON_CHINESE_16K",
            voice_format=str(env.get("SEEWO_ASR_VOICE_FORMAT", "")).strip(),
            sample_rate=int(number("SEEWO_ASR_SAMPLE_RATE", 16_000)),
            packet_ms=int(number("SEEWO_ASR_PACKET_MS", PACKET_MS_DEFAULT)),
            speed=number("SEEWO_ASR_SPEED", 1.0),
            max_reconnects=int(number("SEEWO_ASR_MAX_RECONNECTS", 3)),
            end_timeout_ms=int(number("SEEWO_ASR_END_TIMEOUT_MS", END_TIMEOUT_MS)),
            emit_partials=flag("SEEWO_ASR_EMIT_PARTIALS", True),
            partial_interval_ms=int(
                number("SEEWO_ASR_PARTIAL_INTERVAL_MS", 2_000)
            ),
            partial_min_chars=int(number("SEEWO_ASR_PARTIAL_MIN_CHARS", 3)),
        )


@dataclass(frozen=True)
class AudioPacket:
    data: bytes
    start_ms: int
    end_ms: int

    @property
    def duration_ms(self) -> int:
        return self.end_ms - self.start_ms


class PacketSource(Protocol):
    def iter_packets(self, start_ms: int = 0) -> Iterator[AudioPacket]: ...


@dataclass
class ListPacketSource:
    """测试与 mock 用：按给定分片顺序回放，start_ms 用于续传定位。"""

    packets: Sequence[AudioPacket]

    def iter_packets(self, start_ms: int = 0) -> Iterator[AudioPacket]:
        for packet in self.packets:
            if packet.end_ms > start_ms:
                yield packet


@dataclass
class FilePacketSource:
    """按字节率切分音频文件。

    aac_direct 时按文件平均字节率估算 200 ms 分片；真实联调若发现服务端要求
    对齐 ADTS 帧，再换成 remux 后的 AAC/ADTS 流。PCM 路径按 16-bit 单声道精确切分。
    """

    path: Path
    audio_duration_ms: int
    packet_ms: int = PACKET_MS_DEFAULT
    sample_rate: int = 16_000
    pcm_s16le: bool = False

    def __post_init__(self) -> None:
        self.path = Path(self.path)
        if self.audio_duration_ms <= 0:
            raise ValueError("audio_duration_ms 必须为正数")

    def iter_packets(self, start_ms: int = 0) -> Iterator[AudioPacket]:
        size = self.path.stat().st_size
        if self.pcm_s16le:
            bytes_per_ms = self.sample_rate * 2 / 1000.0
        else:
            bytes_per_ms = size / float(self.audio_duration_ms)
        chunk = max(1, int(round(bytes_per_ms * self.packet_ms)))
        offset = int(round(bytes_per_ms * max(0, start_ms)))
        with self.path.open("rb") as handle:
            handle.seek(min(offset, size))
            cursor_ms = max(0, start_ms)
            while True:
                data = handle.read(chunk)
                if not data:
                    return
                duration = int(round(len(data) / bytes_per_ms)) if bytes_per_ms else self.packet_ms
                duration = max(1, duration)
                yield AudioPacket(data=data, start_ms=cursor_ms, end_ms=cursor_ms + duration)
                cursor_ms += duration


class StreamPacer:
    """同时满足平均实时率与“1 秒内最多 3 秒音频”的发送节流。"""

    def __init__(
        self,
        speed: float = 1.0,
        max_burst_ms: int = MAX_BURST_MS,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        if not 0 < speed <= 3.0:
            raise ValueError("speed 必须在 (0, 3] 之间")
        self.speed = speed
        self.max_burst_ms = max_burst_ms
        self._clock = clock
        self._sleep = sleep
        self._sent: List[tuple] = []
        self._next_at: Optional[float] = None

    def pace(self, duration_ms: int) -> None:
        now = self._clock()
        while True:
            self._prune(now)
            burst = sum(item[1] for item in self._sent)
            if burst + duration_ms <= self.max_burst_ms:
                break
            oldest = self._sent[0][0]
            self._sleep(max(0.001, 1.0 - (now - oldest)))
            now = self._clock()
        if self._next_at is None:
            deadline = now
        else:
            deadline = self._next_at
        if now < deadline:
            self._sleep(deadline - now)
            now = self._clock()
        self._sent.append((now, duration_ms))
        # 以音频时间轴为基准推进，而不是以上一次实际发送时刻为基准。
        # 后者会把每包的调度/序列化开销逐包累加，长课程会稳定拖慢输入。
        self._next_at = deadline + (duration_ms / 1000.0) / self.speed

    def _prune(self, now: float) -> None:
        self._sent = [item for item in self._sent if now - item[0] < 1.0]


@dataclass(frozen=True)
class AsrResult:
    voice_id: str
    index: int
    start_ms: int
    end_ms: int
    text: str
    slice_type: int
    final: bool

    @property
    def stable(self) -> bool:
        return self.slice_type == 2 or (self.slice_type < 0 and self.final)


def _first(payload: Mapping[str, object], keys: Iterable[str], default=None):
    for key in keys:
        if key in payload and payload[key] is not None:
            return payload[key]
    return default


def parse_result(payload: object) -> Optional[AsrResult]:
    """解析平台响应。

    边界：握手 query 是 snake_case，响应 JSON 是 camelCase。这里只认响应字段
    `voiceText` / `voiceId` / `startTime` / `endTime` / `index` / `sliceType` /
    `finalFlag` / `wordList`，不要拿 query 的 `voice_format` 之类名字来套。
    只把 sliceType=2（或没有 sliceType 但 finalFlag=1）视为稳定片段。
    """
    if not isinstance(payload, dict):
        return None
    raw_code = payload.get("code")
    if raw_code is not None and str(raw_code).strip() not in ("0", ""):
        return None
    body = payload.get("data") or payload.get("result") or payload
    if not isinstance(body, dict):
        return None
    text = str(_first(body, ("voiceText",), "") or "").strip()
    if not text:
        return None
    raw_slice = _first(body, ("sliceType",), None)
    try:
        slice_type = int(raw_slice) if raw_slice is not None else -1
    except (TypeError, ValueError):
        slice_type = -1
    raw_final = _first(body, ("finalFlag",), False)
    final = bool(raw_final) if not isinstance(raw_final, str) else raw_final.lower() in ("1", "true", "yes")
    if slice_type not in (0, 1, 2, -1):
        slice_type = -1
    start_ms = _first(body, ("startTime",), 0)
    end_ms = _first(body, ("endTime",), start_ms)
    try:
        start = int(start_ms)
        end = int(end_ms)
    except (TypeError, ValueError):
        return None
    if end < start:
        return None
    voice_id = str(_first(body, ("voiceId",), "voice"))
    raw_index = _first(body, ("index",), 0)
    try:
        index = int(raw_index)
    except (TypeError, ValueError):
        index = 0
    return AsrResult(
        voice_id=voice_id,
        index=index,
        start_ms=start,
        end_ms=end,
        text=text,
        slice_type=slice_type,
        final=final,
    )


def load_env_file(path: Optional[Path] = None, environ: Optional[Mapping[str, str]] = None) -> Dict[str, str]:
    """读取项目根目录 .env；进程环境变量优先。不做密钥输出。"""
    env: Dict[str, str] = {}
    target = Path(path) if path else Path(__file__).resolve().parent.parent / ".env"
    if target.exists():
        for raw in target.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            value = value.strip()
            if value and value[:1] in "\"'":
                end = value.find(value[0], 1)
                if end != -1:
                    value = value[1:end]
            else:
                for marker in (" #", "\t#"):
                    if marker in value:
                        value = value.split(marker, 1)[0].rstrip()
                        break
            env[key.strip()] = value
    source = dict(env)
    overrides = os.environ if environ is None else environ
    source.update({k: v for k, v in overrides.items() if k in env or k.startswith("SEEWO_")})
    return source


class TicketProvider:
    """通过 helper 命令取 ticket；只接受 stdout 的单行结果。"""

    def __init__(self, command: str, timeout: float = 10.0) -> None:
        self.command = command
        self.timeout = timeout

    def get(self) -> str:
        if not self.command.strip():
            raise AsrError("SEEWO_TICKET_HELPER 未配置")
        try:
            proc = subprocess.run(
                shlex.split(self.command),
                shell=False,
                capture_output=True,
                text=True,
                timeout=self.timeout,
            )
        except subprocess.TimeoutExpired as exc:
            raise AsrError("ticket helper 超时") from exc
        if proc.returncode != 0:
            detail = (proc.stderr or "").strip().splitlines()
            raise AsrError("ticket helper 失败：" + (detail[-1] if detail else f"exit={proc.returncode}"))
        lines = [line.strip() for line in (proc.stdout or "").splitlines() if line.strip()]
        if len(lines) != 1:
            raise AsrError(f"ticket helper 必须只输出一行 ticket，实际 {len(lines)} 行")
        return lines[0]


class MockTransport:
    """本地 mock：按脚本回复消息，并记录所有发送内容。"""

    def __init__(self, replies: Optional[Sequence[str]] = None, fail_after_sends: Optional[int] = None) -> None:
        self.replies: "queue.Queue[str]" = queue.Queue()
        for item in replies or ():
            self.replies.put(item)
        self.sent: List[bytes] = []
        self.sent_text: List[str] = []
        self.fail_after_sends = fail_after_sends
        self.closed = False

    def send(self, data: bytes) -> None:
        if self.fail_after_sends is not None and len(self.sent) >= self.fail_after_sends:
            raise ConnectionError("mock send failure")
        self.sent.append(data)

    def send_text(self, text: str) -> None:
        self.sent_text.append(text)

    def recv(self, timeout: float) -> Optional[str]:
        try:
            return self.replies.get(timeout=timeout)
        except queue.Empty:
            return None

    def close(self) -> None:
        self.closed = True


class AsrStreamSession:
    """一次课程内的流式会话：发送、收取、去重、重连、收尾。"""

    def __init__(
        self,
        course_id: str,
        config: AsrConfig,
        tickets: TicketProvider,
        transport_factory: Callable[[str, AsrConfig], Transport],
        packets: PacketSource,
        pacer: Optional[StreamPacer] = None,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
        on_connection: Optional[Callable[[], None]] = None,
    ) -> None:
        self.course_id = course_id
        self.config = config
        self.tickets = tickets
        self.transport_factory = transport_factory
        self.packets = packets
        self.pacer = pacer or StreamPacer(config.speed, config.max_burst_ms, clock, sleep)
        self._clock = clock
        self._sleep = sleep
        self._on_connection = on_connection
        self._seen: Set[tuple] = set()
        self._next_index: Dict[str, int] = {}
        self._utterances: Dict[tuple, dict] = {}
        self._partial_last: Dict[tuple, tuple] = {}

    def run(self) -> Iterator[TranscriptSegment]:
        attempt = 0
        resume_ms = 0
        while True:
            ticket = self.tickets.get()
            transport = self.transport_factory(ticket, self.config)
            if self._on_connection is not None:
                self._on_connection()
            inbox: "queue.Queue[object]" = queue.Queue()
            stop = threading.Event()
            finished = threading.Event()

            def reader() -> None:
                while not stop.is_set():
                    try:
                        message = transport.recv(0.2)
                    except Exception as exc:  # 连接层异常交给主线程重连
                        inbox.put(exc)
                        finished.set()
                        return
                    if message is None:
                        continue
                    inbox.put(message)
                    if self._is_terminal_message(message):
                        finished.set()
                        return

            thread = threading.Thread(target=reader, name="asr-reader", daemon=True)
            thread.start()
            try:
                yield from self._stream_once(transport, inbox, finished, resume_ms)
                return
            except (ConnectionError, OSError, AsrReconnectError) as exc:
                attempt += 1
                if attempt > self.config.max_reconnects:
                    raise AsrReconnectError(
                        f"ASR 连接重试 {attempt - 1} 次仍失败，课程需整课重跑：{exc}"
                    ) from exc
                resume_ms = max(0, self._last_sent_ms - RESUME_BACKOFF_MS)
            finally:
                stop.set()
                try:
                    transport.close()
                except Exception:
                    pass
                thread.join(timeout=1.0)

    @property
    def _last_sent_ms(self) -> int:
        return getattr(self, "_sent_ms", 0)

    def _stream_once(
        self,
        transport: Transport,
        inbox: "queue.Queue[object]",
        finished: threading.Event,
        resume_ms: int,
    ) -> Iterator[TranscriptSegment]:
        last_send_at: Optional[float] = None
        for packet in self.packets.iter_packets(resume_ms):
            now = self._clock()
            if last_send_at is not None and (now - last_send_at) * 1000 > self.config.gap_timeout_ms:
                raise AsrReconnectError("包间隔超过 6 秒")
            self.pacer.pace(packet.duration_ms)
            transport.send(packet.data)
            self._sent_ms = packet.end_ms
            last_send_at = self._clock()
            for item in self._drain(inbox):
                if item is None:
                    continue
                if isinstance(item, Exception):
                    raise AsrReconnectError(f"接收失败：{item}")
                if self._is_terminal_message(item):
                    continue
                segment = self._to_segment(item)
                if segment is not None:
                    yield segment
        transport.send_text(json.dumps({"type": "end"}, separators=(",", ":")))
        deadline = self._clock() + self.config.end_timeout_ms / 1000.0
        while self._clock() < deadline:
            for item in self._drain(inbox, wait=0.2):
                if item is None:
                    continue
                if isinstance(item, Exception):
                    # 课程结束后的连接关闭是正常现象，尾段已收到的结果优先保留。
                    return
                if self._is_terminal_message(item):
                    return
                segment = self._to_segment(item)
                if segment is not None:
                    yield segment
            if finished.is_set():
                break
            self._sleep(0.05)

    def _drain(self, inbox: "queue.Queue[object]", wait: float = 0.0) -> Iterator[object]:
        first = True
        while True:
            try:
                item = inbox.get(timeout=wait if first else 0)
            except queue.Empty:
                return
            first = False
            yield item

    @staticmethod
    def _is_end_message(message: object) -> bool:
        if not isinstance(message, str):
            return False
        try:
            payload = json.loads(message)
        except json.JSONDecodeError:
            return False
        return isinstance(payload, dict) and str(payload.get("type", "")).lower() == "end"

    @classmethod
    def _is_terminal_message(cls, message: object) -> bool:
        """课程级结束信号：文本 end，或无文本、finalFlag=1 的控制帧。"""
        if cls._is_end_message(message):
            return True
        if not isinstance(message, str):
            return False
        try:
            payload = json.loads(message)
        except json.JSONDecodeError:
            return False
        if not isinstance(payload, dict):
            return False
        body = payload.get("data") or payload.get("result") or payload
        if not isinstance(body, dict):
            return False
        text = str(body.get("voiceText") or "").strip()
        final = body.get("finalFlag")
        if isinstance(final, str):
            final = final.strip().lower() in ("1", "true", "yes")
        return bool(final) and not text

    def _to_segment(self, message: object) -> Optional[TranscriptSegment]:
        if not isinstance(message, str):
            return None
        try:
            payload = json.loads(message)
        except json.JSONDecodeError:
            return None
        result = parse_result(payload)
        if result is None:
            return None

        is_stable = result.stable
        is_partial = (not is_stable) and result.slice_type in (0, 1)
        if not is_stable and not (self.config.emit_partials and is_partial):
            return None

        utterance_key = (result.voice_id, result.index)
        index = self._resolve_utterance_index(result, is_stable)
        if index is None:
            return None

        if is_partial:
            if len(result.text) < self.config.partial_min_chars:
                return None
            previous = self._partial_last.get(utterance_key)
            if previous is not None:
                previous_text, previous_end = previous
                if result.text == previous_text:
                    return None
                punctuation = result.text.rstrip().endswith(("?", "？"))
                if (
                    result.end_ms - previous_end < self.config.partial_interval_ms
                    and not punctuation
                ):
                    return None
            self._partial_last[utterance_key] = (result.text, result.end_ms)
        else:
            self._partial_last.pop(utterance_key, None)
            final_key = (
                result.voice_id,
                index,
                result.start_ms,
                result.end_ms,
                result.text,
            )
            if final_key in self._seen:
                return None
            self._seen.add(final_key)

        return TranscriptSegment(
            course_id=self.course_id,
            voice_id=result.voice_id,
            index=index,
            start_ms=result.start_ms,
            end_ms=result.end_ms,
            text=result.text,
            stable=is_stable,
            final=result.final,
        )

    def _resolve_utterance_index(
        self, result: AsrResult, is_stable: bool
    ) -> Optional[int]:
        """给同一句话分配稳定的本地 index；重连重放不能生成新片段。"""
        key = (result.voice_id, result.index)
        state = self._utterances.get(key)
        if state is not None and state["finalized"]:
            # 同一服务端 index 在终稿后再次出现：只有明显从新时间点开始才算新句。
            if result.start_ms >= state["last_end_ms"] - 100:
                state = None
            else:
                return None
        if state is None:
            index = self._next_index.get(result.voice_id, 0)
            self._next_index[result.voice_id] = index + 1
            state = {
                "segment_index": index,
                "last_end_ms": result.end_ms,
                "finalized": False,
            }
            self._utterances[key] = state
        else:
            state["last_end_ms"] = max(state["last_end_ms"], result.end_ms)
        if is_stable:
            state["finalized"] = True
        return int(state["segment_index"])
