# 017 最终跑批只读核对（2026-11-10）

对象：`data/runs/s3_full_017_final/e09248d0663b4773a3c2c24a599dfe7c`  
对照：`data/runs/s3_full_017_pacer/e09248d0663b4773a3c2c24a599dfe7c`  
方式：只读 `manifest.json`、`checkpoint.json`、`segments.jsonl`、`events.jsonl`、`event_revisions.jsonl`、`segment_revisions.jsonl`；未启动 ASR、WebSocket、NLP 或批量回放。

## 1. 结论

`s3_full_017_final` 是一次有效的完整课运行，可作为课程 017 的实时性证据；它不是 17 课全量证据，也不是事件级质量证据。

| 项目 | 结果 |
| --- | ---: |
| `status` | `completed` |
| 音频 / 墙钟 | 2,032,832 ms / 2,033,860 ms（约 1.0005 倍速） |
| `tail_unprocessed_ms` | 0 |
| `errors.jsonl` | 空 |
| ASR 连接数 | 1 |
| 片段总数 / 稳定片段 | 157 / 152 |
| 最终事件数 | 28 |
| 分析队列高水位 / 结束时积压 | 2 / 0 |
| 最终事件 P50 / P95 / max | 1.07s / 5.02s / 8.30s |

## 2. 28 vs 29：差异不是 ASR 文本

`final` 为 28 个事件，`pacer` 为 29 个事件。两轮的 152 个稳定片段按 `(start_ms, end_ms, text)` 逐条比较完全一致，因此事件数差异不能归因于 ASR 转写不同。

两处具体差异：

| 时间窗 | `final` | `pacer` |
| --- | --- | --- |
| 617,100 ms 起 | `617100–647120`，`closed_superseded` | `617100–661640`，`closed_no_response` |
| 1,282,700 ms 起 | 一个 `1282700–1431700` 事件 | `1282700–1333800` 与 `1333800–1431700` 两个事件 |

### 2.1 617,100 ms 处

`final` 在 `08:42:00.405Z` 用片段 `647120–648840`（当时文本为“李四成”）打开了候选事件 `evt_f0d69162d14519b0`，并在同一时刻把上一个事件 `evt_b4c662a4e468af16` 以 `647120` 结束、状态记为 `closed_superseded`。该候选在 `08:42:02.792Z` 被终稿修订撤回，但上一个事件已经写入的 `end_ms=647120` 和 `closed_superseded` 没有恢复。

`pacer` 没有打开这个候选，因此上一个事件按 30 秒无响应规则自然结束于 `631640 + 30000 = 661640`，状态为 `closed_no_response`。

### 2.2 1,282,700 ms 处

`final` 在 `08:52:26.025Z` 打开候选事件 `evt_cc0cc9ccbbbadf2d`，`08:52:30.246Z` 撤回；随后 `08:52:39.951Z` 又以同一片段打开了 `evt_dda009d3abc0c393`，并把 `1311820`、`1333800`、`1341220` 三个后续片段并入同一事件。

`pacer` 中 `evt_cc0cc9ccbbbadf2d` 没有被撤回，`1311820` 没有并入，因此它在 `1333800` 被后继候选取代，形成两个事件。

两轮中 `1282700` 片段的 10 次 ASR 修订（文本、起止时间、`stable` 标记）完全一致。差异来自分析决策与缓存状态，而不是音频或 ASR 输出：

- `pacer`：NLP 调用 175 次，缓存命中 6 次；
- `final`：NLP 调用 54 次，缓存命中 168 次；
- 两轮 manifest 都没有写入实际 `model_version` / `prompt_version`，因此不能证明两轮使用的是完全相同的分析配置。

### 2.3 影响

- 同一份稳定 ASR 输入并不保证同一套事件边界；候选事件被撤回后，前一个事件可能保留过早的结束时间和错误的结束状态。
- 候选事件是否把后续片段并入，会改变事件分组，进而改变事件计数。
- 因此 **28 与 29 都不能直接当作“正确事件数”**；事件数差异必须先解释，不能用于质量比较。
- 本轮 `final` 仍是有效的实时性样本，因为延迟统计使用的是每个最终事件首次输出的 timing，而不是事件总数。

### 2.4 最小复现

`scripts/reproduce_retraction_state.py` 用合成片段复现同一状态机缺陷，不调用 ASR/NLP：

```bash
python3 scripts/reproduce_retraction_state.py --fail-on-bug
```

当前输出 `bug_reproduced: true`：前一个事件在候选打开时被写成 `closed_superseded`、
`end_ms=5000`；候选被撤回后，它仍保持该状态，`active_event_id=None`。期望是恢复为
`open`、`end_ms=None`，并重新成为活动事件。

## 3. 延迟复核

`python3 scripts/latency_summary.py --run-root data/runs/s3_full_017_final`：

```text
全部 timing：36；最终事件：28
最终事件 P50 / P95 / max：1.07s / 5.02s / 8.30s
全部 timing P50 / P95 / max：1.04s / 5.02s / 8.30s
验收线 P95 ≤ 30s：通过
```

8 个 timing 对应后来被撤回的候选事件，已从最终事件 P95 中排除。单课 28 个最终事件达到工具的样本门槛。

分项数据取自主线程生成的 `data/qc/latency_breakdown_017.json`（只统计 28 个最终事件）：

| 阶段 | P50 | P95 | max |
| --- | ---: | ---: | ---: |
| ASR 出字 `asr_latency_ms` | 0 ms | 1029 ms | 1089 ms |
| 分析排队 `queue_wait_ms` | 1018 ms | 1192 ms | 5013 ms |
| 模型/分析 `model_latency_ms` | 1 ms | 2142 ms | 7282 ms |
| 结果落盘/发出 `post_analysis_ms` | 6 ms | 12 ms | 12 ms |
| 总体 `total_latency_ms` | 1073 ms | 5018 ms | 8302 ms |

### 3.1 `queue_wait_ms` 口径

`final` 运行发生在提交 `bb9f5b4` 之前，manifest 里保存的是旧公式：

```text
queue_wait = analyze_started_wall - asr_ready_wall
```

该公式把 ASR 首个片段到达前的等待也算进排队，P95 会虚高到约 24.8 秒。当前代码和 `data/qc/latency_breakdown_017.json` 已改为：

```text
queue_wait = analyze_started_wall - max(asr_ready_wall, evidence_end)
```

复算后排队 P95 为 1192 ms，最大值 5013 ms。引用分项时应使用后者，不能直接引用 manifest 里的旧 `queue_wait_ms`。

### 3.2 `asr_latency_ms` 的已知限制

`TimingAsr.segment_arrival_wall_ms` 使用 `setdefault(segment_id, wall)`，记录的是该片段**第一次**到达的墙钟时间，通常是较早的 partial；事件真正使用的可能是后续 stable 修订。结果是：

- 28 个最终事件中有 24 个 `asr_latency_ms` 被截断为 0；
- 该字段只能解释为“ASR 相对原始音频结束时间的迟到量/下界”，不是完整的 ASR 处理耗时；
- 若要严格满足“分别记录 ASR、模型、整体耗时”，需要记录触发事件的修订到达时间，以及对应音频包的发送时间。

总体延迟 `output_wall - evidence_end` 仍然按“事件首次输出相对触发片段结束”计算，可用于本轮 P95 验收；但 ASR 分项不能单独当作完整 ASR 时延。

## 4. 建议的修复优先级

1. **事件状态修复**：候选事件被撤回时，如果它曾取代前一个活动事件，应恢复前一个事件的 `end_ms` 与 `status`，或只在 stable 片段上执行“取代前事件”的副作用。需要回归测试覆盖“候选打开 → 前事件被 supersede → 候选被 retract”。
2. **可复现性**：manifest 记录实际 `model_version`、`prompt_version`、NLP 缓存键版本或 prompt 哈希，避免把缓存差异误判为模型效果差异。
3. **ASR 分项**：记录每个片段修订的到达时间与对应发送时间，解决 `setdefault` 只保留首个 partial 的问题。
4. **质量口径**：先冻结事件级人工区间，再计算事件级 P/R；在此之前不要用 28/29 或片段级 91.7%/86.8% 代替事件级验收。
