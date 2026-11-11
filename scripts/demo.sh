#!/usr/bin/env bash
# 001 前 180 秒演示。默认 live：真实 ASR；replay：已存片段 + 已存判定的兜底回放。
#
#   ./scripts/demo.sh          # live，真实 ASR（1 倍速，只发送前 180 秒）
#   ./scripts/demo.sh replay   # 兜底回放，不重跑 ASR/模型
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

MODE="${1:-live}"
ARCHIVE="data/demo/demo_001_3min"
COURSE_ID="0aa4115fc0c7487080afd5a47c979363"
AUDIO="data/raw/001_0aa4115f.mp4"
SEGMENTS="data/runs/s3_day_001_016_1x_20261111/$COURSE_ID/segments.jsonl"
DECISIONS="data/replay/batch_v14/001/replay.jsonl"
LIMIT_MS=180000
TMP_DIR="$(mktemp -d "${TMPDIR:-/tmp}/demo_001.XXXXXX")"
trap 'rm -rf "$TMP_DIR"' EXIT

mkdir -p "$ARCHIVE"

print_events() {
  local events_path="$1"
  local out_path="$2"
  python3 - "$events_path" <<'PY' | tee "$out_path"
import json
import sys

rows = [json.loads(line) for line in open(sys.argv[1], encoding="utf-8") if line.strip()]
for row in rows:
    print(json.dumps(row, ensure_ascii=False))
print(f"event_count={len(rows)}")
PY
}

lookup_first() {
  local events_path="$1"
  local run_root="$2"
  local out_path="$3"
  local mid
  mid="$(python3 - "$events_path" <<'PY'
import json
import sys

rows = [json.loads(line) for line in open(sys.argv[1], encoding="utf-8") if line.strip()]
row = rows[0]
print((int(row["start_ms"]) + int(row["end_ms"])) // 2)
PY
)"
  echo "lookup_at_ms=$mid" | tee "$out_path"
  python3 -m classroom_intent lookup \
    --course "$COURSE_ID" \
    --run-root "$run_root" \
    --at-ms "$mid" 2>&1 | tee -a "$out_path"
}

run_live() {
  local out="$ARCHIVE/live"
  rm -rf "$out"
  mkdir -p "$out"
  echo "[1/4] 解码原始音频并截取前 180 秒" >&2
  python3 scripts/decode_audio.py --audio "$AUDIO" --out "$TMP_DIR/001_full.pcm" \
    2> "$out/decode.log"
  head -c $((LIMIT_MS / 1000 * 16000 * 2)) "$TMP_DIR/001_full.pcm" \
    > "$TMP_DIR/001_first180.pcm"
  python3 - "$TMP_DIR/001_first180.pcm" <<'PY' > "$out/pcm_info.txt"
import pathlib
import sys

path = pathlib.Path(sys.argv[1])
size = path.stat().st_size
print("source=data/raw/001_0aa4115f.mp4")
print(f"trimmed_pcm_bytes={size}")
print(f"trimmed_duration_s={size / 32000:.3f}")
print("format=s16le, 16000 Hz, mono")
PY
  cat "$out/decode.log"
  cat "$out/pcm_info.txt"

  echo "[2/4] 真实 ASR + 意图分析（1 倍速，只发送前 180 秒）" >&2
  python3 scripts/run_course.py \
    --audio "$AUDIO" \
    --course-id "$COURSE_ID" \
    --max-duration-ms "$LIMIT_MS" \
    --speed 1.0 \
    --analyzer nlp \
    --run-root "$out" \
    2>&1 | tee "$out/run.log"

  local events="$out/$COURSE_ID/events.jsonl"
  cp "$events" "$out/events.jsonl"
  cp "$out/$COURSE_ID/manifest.json" "$out/manifest.json"
  cp "$out/$COURSE_ID/segments.jsonl" "$out/segments.jsonl"
  cp "$out/$COURSE_ID/errors.jsonl" "$out/errors.jsonl"

  echo "[3/4] 打印事件" >&2
  print_events "$events" "$out/events_print.txt"
  local count
  count="$(tail -1 "$out/events_print.txt" | cut -d= -f2)"
  if [ "$count" -lt 3 ]; then
    echo "[警告] live 仅 ${count} 条（<3）：本次 ASR 分段过长且片段间无 5 秒空隙；可运行 ./scripts/demo.sh replay 使用已存判定兜底。" >&2
  fi
  echo "[4/4] lookup 反查第一条事件中点" >&2
  lookup_first "$events" "$out" "$out/lookup.txt"

  cp "$out/events.jsonl" "$ARCHIVE/events.jsonl"
  cp "$out/events_print.txt" "$ARCHIVE/events_print.txt"
  cp "$out/manifest.json" "$ARCHIVE/manifest.json"
  cp "$out/segments.jsonl" "$ARCHIVE/segments.jsonl"
  cp "$out/errors.jsonl" "$ARCHIVE/errors.jsonl"
  cp "$out/lookup.txt" "$ARCHIVE/lookup.txt"
  rm -rf "$out/_pcm"
  echo "[done] live 归档目录：$out" >&2
}

run_replay() {
  local out="$ARCHIVE/replay"
  local run="$out/run"
  rm -rf "$out"
  mkdir -p "$out"
  echo "[1/4] 截取 0–180 秒的稳定片段与已存判定（不调用 ASR/NLP）" >&2
  python3 - "$SEGMENTS" "$DECISIONS" "$TMP_DIR" "$LIMIT_MS" <<'PY'
import json
import sys
from pathlib import Path

segments_path, decisions_path, out_dir = map(Path, sys.argv[1:4])
limit_ms = int(sys.argv[4])
out_dir.mkdir(parents=True, exist_ok=True)

segments = []
for line in segments_path.open("r", encoding="utf-8"):
    if not line.strip():
        continue
    item = json.loads(line)
    if item.get("stable") and item.get("text", "").strip() and int(item["end_ms"]) <= limit_ms:
        segments.append(item)
segments.sort(key=lambda item: (item["end_ms"], item["start_ms"]))
segment_ids = {item["segment_id"] for item in segments}

decisions = []
for line in decisions_path.open("r", encoding="utf-8"):
    if not line.strip():
        continue
    item = json.loads(line)
    if item["segment_id"] in segment_ids:
        decisions.append(item)
decisions.sort(key=lambda item: (item["end_ms"], item["start_ms"]))

with (out_dir / "segments_180.jsonl").open("w", encoding="utf-8", newline="\n") as handle:
    for item in segments:
        handle.write(json.dumps(item, ensure_ascii=False) + "\n")
with (out_dir / "replay_180.jsonl").open("w", encoding="utf-8", newline="\n") as handle:
    for item in decisions:
        handle.write(json.dumps(item, ensure_ascii=False) + "\n")

print(f"segments={len(segments)}")
print(f"decisions={len(decisions)}")
print(f"limit_ms={limit_ms}")
PY

  echo "[2/4] 确定性事件重放" >&2
  python3 scripts/replay_decisions.py \
    --segments "$TMP_DIR/segments_180.jsonl" \
    --replay "$TMP_DIR/replay_180.jsonl" \
    --out "$run" \
    --limit-ms "$LIMIT_MS" 2>&1 | tee "$out/replay.log"

  cp "$run/events_0-1200.jsonl" "$out/events.jsonl"
  cp "$TMP_DIR/segments_180.jsonl" "$out/segments.jsonl"
  mkdir -p "$run/$COURSE_ID"
  cp "$out/events.jsonl" "$run/$COURSE_ID/events.jsonl"
  cp "$out/segments.jsonl" "$run/$COURSE_ID/segments.jsonl"
  : > "$run/$COURSE_ID/errors.jsonl"
  cp "$run/$COURSE_ID/errors.jsonl" "$out/errors.jsonl"

  python3 - "$out" "$SEGMENTS" "$DECISIONS" "$LIMIT_MS" <<'PY'
import json
import sys
from pathlib import Path

out = Path(sys.argv[1])
segments_path, decisions_path = sys.argv[2], sys.argv[3]
limit_ms = int(sys.argv[4])
events = [json.loads(line) for line in (out / "events.jsonl").open(encoding="utf-8") if line.strip()]
manifest = {
    "course_id": "0aa4115fc0c7487080afd5a47c979363",
    "mode": "deterministic_replay",
    "segments_source": segments_path,
    "decisions_source": decisions_path,
    "limit_ms": limit_ms,
    "segment_count": sum(1 for line in (out / "segments.jsonl").open(encoding="utf-8") if line.strip()),
    "event_count": len(events),
    "asr_rerun": False,
    "nlp_calls": 0,
    "note": "兜底回放：使用 batch_v14 已存稳定片段与逐片段判定，截断到 180 秒。",
}
(out / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
(out / "run" / manifest["course_id"] / "manifest.json").write_text(
    json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
)
PY

  echo "[3/4] 打印事件" >&2
  print_events "$out/events.jsonl" "$out/events_print.txt"
  echo "[4/4] lookup 反查第一条事件中点" >&2
  lookup_first "$out/events.jsonl" "$run" "$out/lookup.txt"
  echo "[done] replay 归档目录：$out" >&2
}

case "$MODE" in
  live) run_live ;;
  replay) run_replay ;;
  *)
    echo "用法：$0 [live|replay]" >&2
    exit 2
    ;;
esac
