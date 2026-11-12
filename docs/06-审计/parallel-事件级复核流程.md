# 事件级候选复核与冻结流程（017）

日期：2026-11-10  
状态：复核表已生成，**人工判定尚未开始**；本文件不产生任何质量指标。

## 1. 产物

候选草稿：

- `data/parallel/event_label_draft_017_v1/threshold_0ms.csv`
- 34 个候选事件，4 个多片段候选，19 个高优先级；全部为 `invite_answer_unspecified`。

复核表：

- `data/parallel/event_label_review_017/review.csv`：人工填写入口；
- `data/parallel/event_label_review_017/review.md`：按 4 个批次展示候选区间、标记和原文；
- `data/parallel/event_label_review_017/summary.json`：候选统计。

复核表由以下命令生成：

```bash
python3 scripts/prepare_event_review_sheet.py \
  --candidates data/parallel/event_label_draft_017_v1/threshold_0ms.csv \
  --out-dir data/parallel/event_label_review_017
```

## 2. 人工填写规则

`review.csv` 每行对应一个候选事件，必须填写：

| 列 | 含义 |
| --- | --- |
| `human_is_event` | `1` 计入目标互动，`0` 不计入；不能留空 |
| `human_intent_types` | 判 1 时必填；`invite_hand_raise` / `invite_stand_answer` / `invite_answer_unspecified`，多标签用分号 |
| `true_end_ms` | 判 1 时必填；回听后学生应答结束的毫秒时间，必须 ≥ `start_ms` |
| `human_end_status` | 可选；`closed_completed` / `closed_no_response` / `closed_superseded` / `closed_course_end` / `closed_interrupted` / `unknown` |
| `human_note` | 判 0 的原因、边界判断依据、是否拆分等 |
| `reviewed_by` | 判 1 时必填 |
| `reviewed_at` | 可选，建议填 ISO 时间 |

`end_ms` 是候选分组内最后一个 ASR 片段的终点，不是学生应答结束时间；判 1 时必须用 `true_end_ms` 修正，不能直接沿用。

## 3. 复核顺序

1. 先看 4 个多片段候选：`draft:...:t0:8-9`、`t0:43-44`、`t0:75-76`、`t0:90-91`；
2. 再看 19 个高优先级：长片段、疑似混入学生回答、源备注要求复核、跨间隙合并；
3. 最后处理普通单片段候选；
4. 对判 1 的候选回听学生应答结束，填 `true_end_ms`；
5. 如果同一候选内包含两轮独立互动，应在 `human_note` 写“需拆分”并先不要冻结，等待拆分为两行候选。

## 4. 冻结

全部行都有 `human_is_event` 后执行：

```bash
python3 scripts/freeze_event_labels.py \
  --review data/parallel/event_label_review_017/review.csv \
  --out data/labels/017_events_frozen.csv
```

冻结工具会：

- 拒绝任何未填 `human_is_event` 的行；
- 拒绝判 1 但缺 `true_end_ms`、`human_intent_types` 或 `reviewed_by` 的行；
- 只输出事件级字段，不输出 `segment_id` / `human_is_event`，避免被 `evaluate_events.py` 当成片段级标签；
- 同时写 `data/labels/017_events_frozen.summary.json`。

## 5. 评估

冻结后运行：

```bash
python3 scripts/evaluate_events.py \
  --labels data/labels/017_events_frozen.csv \
  --events data/runs/s3_full_017_final/e09248d0663b4773a3c2c24a599dfe7c/events.jsonl \
  --out data/labels/017_events_eval.json
```

注意：

- 当前候选只覆盖课程 017 的 `0–1200s`，不是完整课程；
- 只有 `invite_answer_unspecified`，没有举手/起立正例，不能据此报告三类分类指标；
- `s3_full_017_final` 有 28 个最终事件，事件边界存在 28 vs 29 的可复现性问题，见 `docs/06-审计/parallel-017-final核对.md`；
- 事件级 P/R 只有在人工冻结完成后才能计算，当前不能写任何达标结论。

## 6. 验证

新增工具单测：

```text
python3 -m unittest tests.test_event_review_freeze -v
Ran 5 tests
OK
```
