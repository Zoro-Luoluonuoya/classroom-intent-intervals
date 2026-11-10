#!/usr/bin/env python3
"""检查原始音频与 audio_index.csv 是否一致，并验证容器参数。"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from classroom_intent.audio_qc import (  # noqa: E402
    check_audio,
    parse_audio_index,
    render_markdown,
    summarize,
)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="原始音频质检")
    parser.add_argument("--raw-dir", default=str(ROOT / "data" / "raw"))
    parser.add_argument("--index", default=str(ROOT / "data" / "raw" / "audio_index.csv"))
    parser.add_argument("--out", default=str(ROOT / "data" / "runs" / "data_qc.json"))
    parser.add_argument("--markdown", default="", help="可选：输出 Markdown 报告路径")
    parser.add_argument("--no-md5", action="store_true", help="跳过 MD5（更快）")
    args = parser.parse_args(argv)

    index = parse_audio_index(Path(args.index))
    checks = check_audio(Path(args.raw_dir), index, verify_md5=not args.no_md5)
    summary = summarize(checks)

    payload = {"summary": summary, "items": [item.to_dict() for item in checks]}
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    print(
        f"[qc] courses={summary['courses']} ok={summary['ok']} failed={summary['failed']} "
        f"duration={summary['total_duration_h']:.3f}h",
        file=sys.stderr,
    )
    for item in checks:
        if item.problems:
            print(f"[FAIL] {item.filename}: {'；'.join(item.problems)}", file=sys.stderr)
    print(f"[qc] 报告：{out}", file=sys.stderr)

    if args.markdown:
        md = Path(args.markdown)
        md.parent.mkdir(parents=True, exist_ok=True)
        md.write_text(render_markdown(checks), encoding="utf-8")
        print(f"[qc] Markdown：{md}", file=sys.stderr)
    return 0 if summary["failed"] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
