"""真实音频的 ASR 格式探测：按顺序试 voice_format，拿到首个稳定片段即判定成功。"""

from __future__ import annotations

import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterable, Mapping, Optional

from .adapters import SeewoAsrAdapter
from .asr import AsrConfig, AudioPacket, FilePacketSource, PacketSource, TicketProvider
from .models import TranscriptSegment


ROOT = Path(__file__).resolve().parent.parent
DEFAULT_HELPER = f'"{sys.executable}" "{ROOT / "scripts" / "get_ticket.py"}"'


@dataclass
class ProbeResult:
    voice_format: str
    ok: bool
    first_text: str = ""
    first_start_ms: Optional[int] = None
    first_end_ms: Optional[int] = None
    elapsed_ms: int = 0
    packets_sent: int = 0
    bytes_sent: int = 0
    error: str = ""

    def to_dict(self) -> dict:
        return {
            "voice_format": self.voice_format,
            "ok": self.ok,
            "first_text": self.first_text,
            "first_start_ms": self.first_start_ms,
            "first_end_ms": self.first_end_ms,
            "elapsed_ms": self.elapsed_ms,
            "packets_sent": self.packets_sent,
            "bytes_sent": self.bytes_sent,
            "error": self.error,
        }


class _LimitedPackets:
    def __init__(self, inner: PacketSource, limit_ms: int) -> None:
        self.inner = inner
        self.limit_ms = limit_ms
        self.bytes_sent = 0
        self.packets_sent = 0

    def iter_packets(self, start_ms: int = 0) -> Iterable[AudioPacket]:
        for packet in self.inner.iter_packets(start_ms):
            if packet.start_ms >= self.limit_ms:
                return
            if packet.end_ms > self.limit_ms:
                keep = max(1, self.limit_ms - packet.start_ms)
                packet = AudioPacket(packet.data[:keep], packet.start_ms, self.limit_ms)
            self.bytes_sent += len(packet.data)
            self.packets_sent += 1
            yield packet


AdapterFactory = Callable[[str, PacketSource, Mapping[str, str]], Iterable[TranscriptSegment]]


def _default_adapter_factory(
    candidate: str, packets: PacketSource, env: Mapping[str, str]
) -> Iterable[TranscriptSegment]:
    resolved = dict(env)
    resolved["SEEWO_ASR_VOICE_FORMAT"] = "" if candidate == "<empty>" else candidate
    config = AsrConfig.from_env(resolved)
    helper = str(resolved.get("SEEWO_TICKET_HELPER", "")).strip() or DEFAULT_HELPER
    adapter = SeewoAsrAdapter(
        course_id="probe",
        config=config,
        packets=packets,
        ticket_provider=TicketProvider(helper),
        env=resolved,
    )
    return adapter.iter_segments()


def probe_voice_formats(
    audio_path: Path,
    duration_ms: int,
    candidates: Iterable[str],
    env: Mapping[str, str],
    adapter_factory: Optional[AdapterFactory] = None,
    pcm_s16le: bool = False,
) -> list:
    """依次探测候选格式；只要拿到首个稳定片段就停止该候选并返回。

    成功标准不是“连接建立”，而是首个 sliceType=2 且 voiceText 非空的片段。
    """
    factory = adapter_factory or _default_adapter_factory
    results = []
    for candidate in candidates:
        started = time.perf_counter()
        inner = FilePacketSource(
            path=Path(audio_path),
            audio_duration_ms=duration_ms,
            packet_ms=int(env.get("SEEWO_ASR_PACKET_MS", "200") or 200),
            sample_rate=int(env.get("SEEWO_ASR_SAMPLE_RATE", "16000") or 16000),
            pcm_s16le=pcm_s16le,
        )
        packets = _LimitedPackets(inner, duration_ms)
        result = ProbeResult(voice_format=candidate, ok=False)
        stream = None
        try:
            stream = iter(factory(candidate, packets, env))
            # 早期候选（sliceType=1）不能算格式探测成功；必须等到终稿。
            first = next(item for item in stream if item.stable)
            result.ok = True
            result.first_text = first.text
            result.first_start_ms = first.start_ms
            result.first_end_ms = first.end_ms
        except StopIteration:
            result.error = "连接结束但没有稳定片段"
        except Exception as exc:  # 探测阶段需要逐个候选记录原因
            result.error = f"{type(exc).__name__}: {str(exc)[:300]}"
        finally:
            if stream is not None and hasattr(stream, "close"):
                stream.close()
            result.elapsed_ms = int((time.perf_counter() - started) * 1000)
            result.packets_sent = packets.packets_sent
            result.bytes_sent = packets.bytes_sent
        results.append(result)
        if result.ok:
            break
    return results
