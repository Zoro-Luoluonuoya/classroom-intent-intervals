#!/usr/bin/env python3
"""用 10–30 秒真实课堂音频探测 ASR 可接受的 voice_format。

用法：
    python3 scripts/probe_asr.py --audio data/raw/001_xxx.mp4 --duration-ms 30000
    python3 scripts/probe_asr.py --audio ... --candidates AAC,aac,16 --speed 1.0

成功判定：首个 sliceType=2 且 voiceText 非空的片段。连接建立不算成功。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from classroom_intent.asr import load_env_file  # noqa: E402
from classroom_intent.probe import probe_voice_formats  # noqa: E402


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="ASR voice_format 探测")
    parser.add_argument("--audio", required=True, help="原始音频路径（只读）")
    parser.add_argument("--duration-ms", type=int, default=30000, help="探测时长，建议 10000–30000")
    parser.add_argument(
        "--candidates",
        default="AAC,aac,16",
        help="逗号分隔，默认 AAC,aac,16；用 <empty> 表示不下发 voice_format",
    )
    parser.add_argument("--speed", type=float, default=1.0, help="回放倍率，探测建议 1.0")
    parser.add_argument("--pcm", action="store_true", help="输入是 16k 单声道 s16le PCM")
    parser.add_argument("--out", default="", help="把探测报告写到 JSON 文件")
    args = parser.parse_args(argv)

    audio = Path(args.audio)
    if not audio.exists():
        print(f"[错误] 音频不存在：{audio}", file=sys.stderr)
        return 2
    if args.duration_ms <= 0:
        print("[错误] --duration-ms 必须为正数", file=sys.stderr)
        return 2

    env = dict(load_env_file(ROOT / ".env"))
    env["SEEWO_ASR_SPEED"] = str(args.speed)
    candidates = [item.strip() for item in args.candidates.split(",") if item.strip()]
    results = probe_voice_formats(
        audio_path=audio,
        duration_ms=args.duration_ms,
        candidates=candidates,
        env=env,
        pcm_s16le=args.pcm,
    )

    for item in results:
        status = "OK" if item.ok else "FAIL"
        print(
            f"[{status}] voice_format={item.voice_format!r} "
            f"elapsed={item.elapsed_ms}ms packets={item.packets_sent} bytes={item.bytes_sent}",
            file=sys.stderr,
        )
        if item.ok:
            print(f"        首片段 {item.first_start_ms}–{item.first_end_ms}ms：{item.first_text}", file=sys.stderr)
        elif item.error:
            print(f"        {item.error}", file=sys.stderr)

    payload = {
        "audio": str(audio),
        "duration_ms": args.duration_ms,
        "speed": args.speed,
        "pcm_s16le": args.pcm,
        "results": [item.to_dict() for item in results],
        "accepted": next((item.voice_format for item in results if item.ok), None),
    }
    if args.out:
        target = Path(args.out)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"报告已写入 {target}", file=sys.stderr)
    else:
        print(json.dumps(payload, ensure_ascii=False))
    return 0 if payload["accepted"] else 1


if __name__ == "__main__":
    sys.exit(main())
