"""源 AAC/MP4 → 16 kHz 单声道 s16le 裸 PCM（afconvert，无 ffmpeg 依赖）。"""

from __future__ import annotations

import subprocess
import struct
from pathlib import Path


class DecodeError(RuntimeError):
    pass


def decode_to_pcm16(src: Path, dst: Path, sample_rate: int = 16_000) -> Path:
    src = Path(src)
    dst = Path(dst)
    if not src.exists():
        raise DecodeError(f"源音频不存在：{src}")
    dst.parent.mkdir(parents=True, exist_ok=True)
    wav = dst.with_suffix(dst.suffix + ".wav.tmp")
    try:
        proc = subprocess.run(
            [
                "/usr/bin/afconvert",
                "-f",
                "WAVE",
                "-d",
                f"LEI16@{sample_rate}",
                "-c",
                "1",
                str(src),
                str(wav),
            ],
            capture_output=True,
            text=True,
            timeout=1800,
        )
        if proc.returncode != 0:
            detail = (proc.stderr or proc.stdout or "").strip().splitlines()
            raise DecodeError("afconvert 失败：" + (detail[-1] if detail else str(proc.returncode)))
        _extract_wav_pcm(wav, dst, sample_rate)
        return dst
    finally:
        if wav.exists():
            wav.unlink()


def _extract_wav_pcm(wav: Path, dst: Path, sample_rate: int) -> None:
    """WAVE_FORMAT_EXTENSIBLE 也不怕：直接按 RIFF chunk 取 data。"""
    with wav.open("rb") as handle:
        header = handle.read(12)
        if len(header) < 12 or header[:4] not in (b"RIFF", b"RF64") or header[8:12] != b"WAVE":
            raise DecodeError("afconvert 输出不是 WAVE")
        fmt = None
        while True:
            chunk_header = handle.read(8)
            if len(chunk_header) < 8:
                raise DecodeError("WAVE 中没有找到 data 块")
            chunk_id, size = chunk_header[:4], struct.unpack("<I", chunk_header[4:])[0]
            if chunk_id == b"fmt ":
                fmt = handle.read(size)
            elif chunk_id == b"data":
                if fmt is None:
                    raise DecodeError("WAVE data 出现在 fmt 之前")
                tag, channels, rate = struct.unpack("<HHI", fmt[:8])
                bits = struct.unpack("<H", fmt[14:16])[0]
                if tag == 0xFFFE and len(fmt) >= 26:
                    tag = struct.unpack("<H", fmt[24:26])[0]
                if tag != 1:
                    raise DecodeError(f"WAVE 编码不是 PCM：tag={tag}")
                if channels != 1 or rate != sample_rate or bits != 16:
                    raise DecodeError(
                        f"解码参数不符：channels={channels} rate={rate} bits={bits}"
                    )
                remaining = size
                with dst.open("wb") as out:
                    while remaining > 0:
                        block = handle.read(min(1 << 20, remaining))
                        if not block:
                            break
                        out.write(block)
                        remaining -= len(block)
                return
            else:
                handle.seek(size + (size % 2), 1)
