# 17 节验收核对口径（完整运行）

日期：2026-11-11
对应需求：需求原文 3.1「完整运行」
当前跑批：`data/runs/s3_day_001_016_1x_20261111`（只读核对）
工具：`scripts/batch_audit.py`（只读，不写任何文件）

> 后续状态（2026-11-11 17:45）：本节第 6 节是 09:04 的试跑快照，不是最终结果。该批 001–016 已于 15:09 全部 `completed`，0 失败、0 尾部未处理；017 整课另行运行完成。当前汇总见 `docs/05-验收与交付/进展汇报.md` 与 `docs/05-验收与交付/逐课分析结果-16课.md`。

## 1. 范围说明

本文沿用项目里的“17 节”口径，但**当前 run 的 `batch_plan.json` 实际是 16 节：001–016**，`course_count=16`。审计以 `batch_plan.json` 的课程列表为准，不补造第 17 节；如果最终验收要求第 17 节，需要另一次 run 或补充计划。

当前批处理目录只读；`batch_manifest.json` 由批处理在结束时才写，运行中不存在是正常现象，不能据此判断整批失败。

## 2. 状态口径（只使用现有字段）

| 审计状态 | 判定依据 | 事件数 | 尾部未处理 | 错误摘要 | 说明 |
| --- | --- | ---: | ---: | --- | --- |
| `completed` | `manifest.status == "completed"` | `manifest.event_count` | `manifest.tail_unprocessed_ms`，要求为 0 | `manifest.error` 应为空 | 终态；若 `tail_unprocessed_ms != 0`、`ended_at` 为空或 `error` 非空，保留 `completed` 但记审计告警 |
| `failed` | `manifest.status == "failed"` | `manifest.event_count` | `manifest.tail_unprocessed_ms` | `manifest.error`；可补充 `errors.jsonl` 最后一条 | 终态；单课失败不阻断批处理 |
| `partial` | `manifest.status == "partial"` | `manifest.event_count` | `manifest.tail_unprocessed_ms` | `manifest.interruption_reason`；可补充 `errors.jsonl` | 终态；表示主动截断/中断，不是 completed |
| `running` | `manifest.status == "running"` | `manifest.event_count` | `audio_duration_ms - checkpoint.last_processed_audio_ms` | `manifest.error` 通常为空 | 非终态；manifest 是启动快照，进度必须看 checkpoint |
| `missing` | `batch_plan` 有课程但 `manifest.json` 缺失/不可解析 | 0 | `batch_plan.audio_duration_ms`（未知则 0） | 音频存在时写“manifest 未生成（可能尚未开始）”；音频不存在时写“音频缺失” | 不是终态；不等于“数据缺失” |
| `skipped` | 批处理续跑跳过 | 取 manifest | 取 manifest | 无 | 仅用于续跑；审计会提示它不是运行结果 |

### 2.1 `completed` 的额外一致性检查

以下情况不改变 `manifest.status`，但审计会输出告警，避免把“写了 completed”直接当成合格：

- `tail_unprocessed_ms != 0`；
- `ended_at` 为空；
- `error` 非空；
- `event_count` 与 `events.jsonl` 实际行数不一致（本工具只读 manifest，不在本脚本内重算 events；需要时另行只读核对）。

### 2.2 `failed` / `partial` 的区别

- `failed`：运行抛异常或连接重试耗尽；看 `manifest.error` 和 `errors.jsonl`。
- `partial`：主动截断、`max_new_segments` 到达或键盘中断；看 `interruption_reason`，不能当作 completed。
- 两者都必须保留 `tail_unprocessed_ms`，不能因为“有错误”就把尾部写成 0。

## 3. 尾部未处理的精确口径

### 3.1 终态（completed / failed / partial）

直接使用 `manifest.tail_unprocessed_ms`。该字段由 `course_runner` 在终态 manifest 中按：

```text
tail_unprocessed_ms = max(0, run_limit_ms - last_processed_audio_ms)
```

写入。不要把 `audio_duration_ms` 与 `last_processed_audio_ms` 的差值另算一套。

### 3.2 running

运行中的 `manifest.last_processed_audio_ms` 可能仍是启动时的 0（当前 001 课就是这种情况）；真正的进度在 `checkpoint.json`：

```text
tail_ms = max(0, manifest.audio_duration_ms - checkpoint.last_processed_audio_ms)
```

`batch_audit.py` 只在 `status == "running"` 时使用 checkpoint；终态仍以 manifest 为准。当前 001 课 manifest 写 `last_processed_audio_ms=0`、`tail_unprocessed_ms=2173488`，但 checkpoint 已经推进到约 1.94M ms，不能用 manifest 的 0 当作真实进度。

### 3.3 missing

`missing` 没有运行结果，也没有可信的 `last_processed_audio_ms`。审计把 `batch_plan.audio_duration_ms` 当作整课未处理量，并在总计中单独列为“未开始/缺失”，避免和已启动课程的尾部混在一起。

## 4. “完整运行”验收判据

对应需求 3.1，整批只有在以下条件全部满足时才可写“完整运行”：

1. `batch_plan` 中每一门课都有终态：`completed` / `failed` / `partial`，不能有 `running` 或 `missing`；
2. 所有 `completed` 课的 `tail_unprocessed_ms == 0`，且 `errors.jsonl` 为空或已解释；
3. 所有 `failed` / `partial` 课都列出课程标识、失败原因和 `tail_unprocessed_ms`；
4. 所有 `missing` 课都列出缺失原因（音频缺失 vs manifest 未生成），不能只写“缺失”；
5. 批处理结束后重新生成一次 `batch_manifest.json`，但其状态不能替代逐课 manifest/checkpoint 核对；
6. 报告里不能把“未开始”写成“失败”，也不能把“failed”写成“completed”。

09:04 的试跑不满足第 1 条：当时 001 为 `running`，其余 15 门尚未创建 manifest；因此当时只能写“跑批进行中”，不能写完整运行完成。后续全量结果见顶部状态说明。

## 5. 工具用法

```bash
python3 scripts/batch_audit.py \
  --run-root data/runs/s3_day_001_016_1x_20261111
```

只读文件：

```text
<run-root>/batch_plan.json
<run-root>/<course_id>/manifest.json
<run-root>/<course_id>/checkpoint.json
<run-root>/<course_id>/errors.jsonl
```

输出五列：课程、状态、事件数、尾部 ms、错误摘要；最后一行是总计：

```text
总计: 课程=16 running=1 missing=15; 事件=0;
尾部未处理=...ms（已启动=...ms，未开始/缺失=...ms）; 审计告警=...
```

可选 `--fail-on-issues`：存在 `failed/partial/missing/skipped` 或审计告警时返回非零；默认只打印，返回 0。

## 6. 当前 run 的试跑结果

试跑时间：2026-11-11 09:04:43 CST。数字会随跑批推进变化，仅作为字段口径验证，不作为最终验收数据。

```text
课程              状态       事件数  尾部 ms    错误摘要
--------------  -------  ---  -------  -------------------------
001/0aa4115fc0  running  0    232548   -
002/1700f5fe67  missing  0    2243640  manifest 未生成（音频存在，可能尚未开始）
003/196c1f5692  missing  0    2333820  manifest 未生成（音频存在，可能尚未开始）
004/1f0cb42eda  missing  0    2139901  manifest 未生成（音频存在，可能尚未开始）
005/24f8d4e725  missing  0    2072064  manifest 未生成（音频存在，可能尚未开始）
006/32c6d4fb51  missing  0    2409792  manifest 未生成（音频存在，可能尚未开始）
007/32e97e79db  missing  0    2503168  manifest 未生成（音频存在，可能尚未开始）
008/39ffa92af3  missing  0    2567872  manifest 未生成（音频存在，可能尚未开始）
009/41bce7555e  missing  0    2128255  manifest 未生成（音频存在，可能尚未开始）
010/4d301a97b8  missing  0    2772544  manifest 未生成（音频存在，可能尚未开始）
011/4e16885044  missing  0    2747049  manifest 未生成（音频存在，可能尚未开始）
012/508545f332  missing  0    2436160  manifest 未生成（音频存在，可能尚未开始）
013/5209788d31  missing  0    2705203  manifest 未生成（音频存在，可能尚未开始）
014/6edadd45de  missing  0    2100590  manifest 未生成（音频存在，可能尚未开始）
015/9d49387500  missing  0    2760240  manifest 未生成（音频存在，可能尚未开始）
016/cc0ed14369  missing  0    2461760  manifest 未生成（音频存在，可能尚未开始）

总计: 课程=16 running=1 missing=15; 事件=0; 尾部未处理=36614606ms
（已启动=232548ms，未开始/缺失=36382058ms）; 审计告警=1
  告警 001/0aa4115fc0: running 尾部取 checkpoint 进度
```

解读：

- 001 是当前正在跑的课，尾部按 checkpoint 算；manifest 的 `last_processed_audio_ms=0` 是启动快照，不是真实进度。
- 002–016 没有 manifest，是 `concurrency=1` 下尚未开始，不是音频缺失；`batch_plan.json` 的 `missing=[]` 也表明计划阶段音频路径都存在。
- 当前没有 `failed` 或 `partial`；这不能证明跑批健康，只能说明尚未出现已落盘的失败。
- 001 的事件数仍为 0，是 manifest 尚未在运行中刷新 `event_count`，不能据此判断该课没有事件；终态以 manifest 为准，运行中要看 checkpoint/events 产物。
