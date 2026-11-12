#!/usr/bin/env python3
"""为 010 / 013 的每个 ASR 片段切出 WAV 短片段，供浏览器直接播放。

背景：预览服务不返回 Accept-Ranges，且 Electron 不带 AAC 解码，直接播 mp4 会报“错误”。
WAV（PCM）在 Chromium 里一定能播，且支持本地文件秒开。

产物：data/clips/<seq>/<no>.wav（16kHz / 单声道 / s16le，段前 1 秒起，最长 12 秒）
"""

from __future__ import annotations

import csv
import json
import subprocess
import tempfile
import wave
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RUN = ROOT / "data/runs/s3_day_001_016_1x_20261111"
RAW = ROOT / "data/raw"
OUT = ROOT / "data/clips"
TARGETS = ["010", "013"]
MAX_CLIP_S = 12.0
PRE_ROLL_S = 1.0
POST_S = 2.0


def decode(mp4: Path, dst: Path) -> None:
    cmd = [
        "afconvert", "-f", "WAVE", "-d", "LEI16@16000", "-c", "1",
        str(mp4), str(dst),
    ]
    subprocess.run(cmd, check=True, capture_output=True)


def main() -> None:
    with (RAW / "audio_index.csv").open(encoding="utf-8-sig") as fh:
        index = {r["序号"]: (r["课程ID"], r["文件名"]) for r in csv.DictReader(fh)}

    for seq in TARGETS:
        course_id, filename = index[seq]
        segs = [
            json.loads(line)
            for line in (RUN / course_id / "segments.jsonl").read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        out_dir = OUT / seq
        out_dir.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory() as tmp:
            full = Path(tmp) / "full.wav"
            decode(RAW / filename, full)
            with wave.open(str(full), "rb") as src:
                params = src.getparams()
                fps = src.getframerate()
                total = src.getnframes()
                raw = src.readframes(total)
            width = params.sampwidth * params.nchannels
            print(f"{seq}: 解码完成 {total / fps:.1f}s，切片 {len(segs)} 段")
            for no, seg in enumerate(segs, 1):
                start = max(0.0, seg["start_ms"] / 1000 - PRE_ROLL_S)
                speak = (seg["end_ms"] - seg["start_ms"]) / 1000
                length = min(MAX_CLIP_S, max(3.0, speak + PRE_ROLL_S + POST_S))
                begin = int(start * fps) * width
                end = min(len(raw), begin + int(length * fps) * width)
                with wave.open(str(out_dir / f"{no:03d}.wav"), "wb") as dst:
                    dst.setparams(params)
                    dst.writeframes(raw[begin:end])

    total_mb = sum(p.stat().st_size for p in OUT.rglob("*.wav")) / 1e6
    print(f"完成：{len(list(OUT.rglob('*.wav')))} 个片段，合计 {total_mb:.1f} MB → {OUT}")


if __name__ == "__main__":
    main()
