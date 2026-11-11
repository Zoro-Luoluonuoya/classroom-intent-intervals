#!/usr/bin/env bash
# 001 前 180 秒回放演示：已存稳定片段 + 已存逐片段判定 → FSM 事件 → lookup 反查。
# 不重跑 ASR、不调用模型；实时链路的 1 条事件留档在 live_asr/，原因见 docs/演示脚本.md。
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

ARCHIVE="data/demo/demo_001_3min"
COURSE_ID="0aa4115fc0c7487080afd5a47c979363"
SEGMENTS="data/runs/s3_day_001_016_1x_20261111/$COURSE_ID/segments.jsonl"
DECISIONS="data/replay/batch_v14/001/replay.jsonl"
LIMIT_MS=180000
TMP_DIR="$(mktemp -d "${TMPDIR:-/tmp}/demo_001.XXXXXX")"
OUT="$ARCHIVE/replay_run"
trap 'rm -rf "$TMP_DIR"' EXIT

mkdir -p "$ARCHIVE" "$OUT"
rm -rf "$OUT/fsm" "$OUT/$COURSE_ID"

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
  --out "$OUT" \
  --limit-ms "$LIMIT_MS" 2>&1 | tee "$ARCHIVE/replay.log"

cp "$OUT/events_0-1200.jsonl" "$ARCHIVE/events.jsonl"
cp "$TMP_DIR/segments_180.jsonl" "$ARCHIVE/segments.jsonl"
mkdir -p "$OUT/$COURSE_ID"
cp "$ARCHIVE/events.jsonl" "$OUT/$COURSE_ID/events.jsonl"
cp "$ARCHIVE/segments.jsonl" "$OUT/$COURSE_ID/segments.jsonl"
: > "$OUT/$COURSE_ID/errors.jsonl"
cp "$OUT/$COURSE_ID/errors.jsonl" "$ARCHIVE/errors.jsonl"

python3 - "$ARCHIVE" "$SEGMENTS" "$DECISIONS" "$LIMIT_MS" <<'PY'
import json
import sys
from pathlib import Path

archive = Path(sys.argv[1])
segments_path, decisions_path = sys.argv[2], sys.argv[3]
limit_ms = int(sys.argv[4])
events = [json.loads(line) for line in (archive / "events.jsonl").open(encoding="utf-8") if line.strip()]
manifest = {
    "course_id": "0aa4115fc0c7487080afd5a47c979363",
    "mode": "deterministic_replay",
    "segments_source": segments_path,
    "decisions_source": decisions_path,
    "limit_ms": limit_ms,
    "segment_count": sum(1 for line in (archive / "segments.jsonl").open(encoding="utf-8") if line.strip()),
    "event_count": len(events),
    "asr_rerun": False,
    "nlp_calls": 0,
    "note": "P0 回放演示：使用 batch_v14 已存稳定片段与逐片段判定，截断到 180 秒。",
}
(archive / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
(archive / "replay_run" / manifest["course_id"] / "manifest.json").write_text(
    json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
)
PY

echo "[3/4] 打印事件" >&2
python3 - "$ARCHIVE/events.jsonl" <<'PY' | tee "$ARCHIVE/events_print.txt"
import json
import sys

rows = [json.loads(line) for line in open(sys.argv[1], encoding="utf-8") if line.strip()]
for row in rows:
    print(json.dumps(row, ensure_ascii=False))
print(f"event_count={len(rows)}")
PY

echo "[4/4] lookup 反查第一条事件中点" >&2
MID="$(python3 - "$ARCHIVE/events.jsonl" <<'PY'
import json
import sys

rows = [json.loads(line) for line in open(sys.argv[1], encoding="utf-8") if line.strip()]
row = rows[0]
print((int(row["start_ms"]) + int(row["end_ms"])) // 2)
PY
)"
echo "lookup_at_ms=$MID" | tee "$ARCHIVE/lookup.txt"
python3 -m classroom_intent lookup \
  --course "$COURSE_ID" \
  --run-root "$OUT" \
  --at-ms "$MID" 2>&1 | tee -a "$ARCHIVE/lookup.txt"

echo "[done] 归档目录：$ARCHIVE" >&2
