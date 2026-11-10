#!/usr/bin/env python3
"""把源 AAC/MP4 解码为 16 kHz 单声道 s16le 裸 PCM。"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from classroom_intent.audio_decode import DecodeError, decode_to_pcm16  # noqa: E402


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="AAC/MP4 → s16le PCM")
    parser.add_argument("--audio", required=True)
    parser.add_argument("--out", required=True)
    args = parser.parse_args(argv)
    try:
        target = decode_to_pcm16(Path(args.audio), Path(args.out))
    except DecodeError as exc:
        print(f"[失败] {exc}", file=sys.stderr)
        return 1
    size = target.stat().st_size
    print(
        f"[ok] {target} bytes={size} duration={size / 32000:.1f}s",
        file=sys.stderr,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
