#!/usr/bin/env bash
# 001 前 180 秒：解码 → 真实流式 ASR（1 倍速）→ 意图事件 → lookup 反查。
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

ARCHIVE="data/demo/demo_001_3min"
COURSE_ID="0aa4115fc0c7487080afd5a47c979363"
AUDIO="data/raw/001_0aa4115f.mp4"
DURATION_MS=180000
TMP_DIR="$(mktemp -d "${TMPDIR:-/tmp}/demo_001.XXXXXX")"
trap 'rm -rf "$TMP_DIR"' EXIT

mkdir -p "$ARCHIVE"
rm -rf "$ARCHIVE/$COURSE_ID" "$ARCHIVE/_pcm"
rm -f "$ARCHIVE/decode.log" "$ARCHIVE/run.log" "$ARCHIVE/events_print.txt" \
      "$ARCHIVE/lookup.txt" "$ARCHIVE/pcm_info.txt"

echo "[1/4] 解码原始音频并截取前 180 秒" >&2
python3 scripts/decode_audio.py --audio "$AUDIO" --out "$TMP_DIR/001_full.pcm" \
  2> "$ARCHIVE/decode.log"
head -c $((DURATION_MS / 1000 * 16000 * 2)) "$TMP_DIR/001_full.pcm" \
  > "$TMP_DIR/001_first180.pcm"
python3 - "$TMP_DIR/001_first180.pcm" <<'PY' > "$ARCHIVE/pcm_info.txt"
import pathlib
import sys

path = pathlib.Path(sys.argv[1])
size = path.stat().st_size
print(f"source=data/raw/001_0aa4115f.mp4")
print(f"trimmed_pcm_bytes={size}")
print(f"trimmed_duration_s={size / 32000:.3f}")
print("format=s16le, 16000 Hz, mono")
PY
cat "$ARCHIVE/decode.log"
cat "$ARCHIVE/pcm_info.txt"

echo "[2/4] 真实 ASR + 意图分析（1 倍速，只发送前 180 秒）" >&2
python3 scripts/run_course.py \
  --audio "$AUDIO" \
  --course-id "$COURSE_ID" \
  --max-duration-ms "$DURATION_MS" \
  --speed 1.0 \
  --analyzer nlp \
  --run-root "$ARCHIVE" \
  2>&1 | tee "$ARCHIVE/run.log"

echo "[3/4] 打印事件" >&2
EVENTS="$ARCHIVE/$COURSE_ID/events.jsonl"
python3 - "$EVENTS" <<'PY' | tee "$ARCHIVE/events_print.txt"
import json
import sys

rows = [json.loads(line) for line in open(sys.argv[1], encoding="utf-8") if line.strip()]
for row in rows:
    print(json.dumps(row, ensure_ascii=False))
print(f"event_count={len(rows)}")
PY

echo "[4/4] lookup 反查第一条事件中点" >&2
MID="$(python3 - "$EVENTS" <<'PY'
import json
import sys

rows = [json.loads(line) for line in open(sys.argv[1], encoding="utf-8") if line.strip()]
if not rows:
    print(30000)
else:
    row = rows[0]
    print((int(row["start_ms"]) + int(row["end_ms"])) // 2)
PY
)"
echo "lookup_at_ms=$MID" | tee "$ARCHIVE/lookup.txt"
python3 -m classroom_intent lookup \
  --course "$COURSE_ID" \
  --run-root "$ARCHIVE" \
  --at-ms "$MID" 2>&1 | tee -a "$ARCHIVE/lookup.txt"

rm -rf "$ARCHIVE/_pcm"
echo "[done] 归档目录：$ARCHIVE" >&2
