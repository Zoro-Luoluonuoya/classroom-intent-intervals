# 课程 017 事件级标注候选草稿

日期：2026-11-10  
状态：**旁路草稿，等待人工复核；不是正式事件级人工标签**  
输入：`data/labels/017_0-600s_frozen.csv`、`data/labels/017_600-1200s_frozen.csv`  
生成器：`scripts/build_event_label_draft.py`  
产物：`data/parallel/event_label_draft_017_v1/`

## 1. 这份草稿解决什么

现有冻结标注是**片段级**的：一行表示一个 ASR 片段内是否出现作答邀请，不是一行一个完整互动事件。事件级验收需要把相邻正例片段合并成区间，并确认学生应答结束位置。

本工具只做可重复的机械分组，不替代人工判断：

- 只读取 `human_is_event=1` 的冻结行；
- 同一课程内按时间排序；
- 若下一片段 `start_ms - 当前分组 end_ms <= 阈值`，就并入同一候选事件；
- 不调用 ASR、WebSocket、NLP，也不读取运行中的 `data/runs/`。

输出行统一带 `label_status=draft_candidate_not_ground_truth`，并且所有候选都设置 `needs_review=1`。即使某行没有额外风险标记，其边界也未经人工确认，不能直接作为验收真值。

## 2. 结果概览

共 100 个片段，其中 38 个正例片段，全部属于课程 `e09248d0663b4773a3c2c24a599dfe7c`，意图类型均为 `invite_answer_unspecified`。

| 阈值 | 候选事件数 | 多片段候选 | 跨正区间隙合并 | 人工复核 |
| ---: | ---: | ---: | ---: | ---: |
| 0 ms | 34 | 4 | 0 | 34/34 |
| 1000 ms | 26 | 10 | 8 | 26/26 |
| 4000 ms | 24 | 11 | 10 | 24/24 |
| 8000 ms | 22 | 11 | 12 | 22/22 |

阈值越大，候选数越少，但合并的是“时间接近”，不是“同一事件”。因此数量更少不代表标注更正确。

## 3. 产物

- `threshold_0ms.csv`：34 个候选，最保守的分割基线；
- `threshold_1000ms.csv`：26 个候选；
- `threshold_4000ms.csv`：24 个候选；
- `threshold_8000ms.csv`：22 个候选；
- `summary.json`：输入统计、分组规则、每阈值数量与复核原因计数。

每个候选 CSV 行包含：

```text
course_id,intent_types,start_ms,end_ms,segment_ids,evidence_text,
needs_review,review_reasons,candidate_id,label_status,
segment_count,duration_ms,source_files
```

`intent_types` 和 `segment_ids` 使用英文分号分隔；`evidence_text` 用 ` || ` 连接被合并片段的原文，保留原文以便回听核对。

## 4. 必须人工判断的地方

### 4.1 所有候选的区间终点

ASR 片段没有说话人分离，也没有“学生应答结束”标记。当前 `end_ms` 只是候选分组内最后一个 ASR 片段的终点，**不等于完整互动区间终点**。按 D-004 口径，人工复核时要回听并延伸到学生应答结束。

### 4.2 长片段与长候选

- 单片段超过 20 秒：标 `long_segment`；
- 候选区间超过 30 秒：标 `long_candidate`。

本批有 10 个长片段。典型是片段 8（60.3 秒）和片段 87（45.38 秒）。长片段可能混入教师讲解、学生回答和下一轮提问，必须回听，不能按文本直接切分。

### 4.3 疑似混入学生回答

两类标记：

- `mixed_student_response_from_note`：冻结行备注明确写了“混入学生回答”；
- `mixed_student_response_suspected`：文本出现“不对不对”“可以可以”“是的，”等应答痕迹。

本批有 1 条备注确认、5 条文本疑似。疑似标记只是提醒复核，不是自动断言说话人。

### 4.4 源标注本来就需要复核

源备注含“复核/暂记/质疑”的片段会标 `source_note_requires_review`。本批 6 个片段带有此类历史备注，包括片段 8、63、73、75、98、99。

### 4.5 跨间隙合并

`merged_across_gap` 会写明合并的是哪两个片段、间隔多少毫秒。高风险例子：

| 阈值 | 合并 | 间隔 | 风险 |
| ---: | --- | ---: | --- |
| 8000 ms | 23 → 25 | 3680 ms | 中间片段 24 不是正例，可能是学生应答或教师过渡；两次提问未必是同一事件 |
| 8000 ms | 73 → 75 | 6640 ms | 中间片段 74 不是正例，合并跨度大 |
| 8000 ms | 9 → 11 | 4020 ms | 中间片段 10 不是正例，可能是另一轮互动 |
| 4000 ms | 100 → 102 | 3920 ms | 中间片段 101 不是正例，是否同一事件需回听 |

因此不建议把 4000/8000 ms 结果直接当事件标签。它们用于暴露“如果合并假设放宽，事件数会怎样变化”。

## 5. 建议的人工复核顺序

1. 以 `threshold_0ms.csv` 的 34 个候选为保守基线；它只合并首尾相接的片段。
2. 先复核 0 ms 下的 4 个多片段候选：片段 `8-9`、`43-44`、`75-76`、`90-91`。
3. 对照 1000 ms 草稿，只合并能确认属于同一轮互动的追问；不要因为间隔小于 1 秒就自动合并。
4. 对每个确认事件回听学生应答结束，修正 `end_ms`；现有草稿不能提供这一信息。
5. 长片段 `8`、`87` 等需要优先拆分或确认是否能作为一个事件。
6. 复核完成后另存为正式事件级标注，例如 `017_events_frozen.csv`；不要把本目录草稿改名为正式标签。

## 6. 验证

合成单测覆盖：

- 阈值等号边界：间隔等于阈值时合并，超过 1 ms 时拆分；
- 0 ms 阈值：首尾相接合并，1 ms 间隙拆分；
- 多标签并集、片段顺序和证据原文；
- 不同课程不合并；
- 空正例输入；
- 已有输出目录拒绝覆盖，原文件内容保持不变；
- 新目录能写出四个阈值 CSV 和 `summary.json`。

执行命令与结果：

```text
python3 -m unittest tests.test_build_event_label_draft -v
Ran 9 tests in 0.003s
OK
```

生成命令：

```text
python3 scripts/build_event_label_draft.py \
  --labels data/labels/017_0-600s_frozen.csv \
           data/labels/017_600-1200s_frozen.csv \
  --thresholds-ms 0,1000,4000,8000 \
  --out-dir data/parallel/event_label_draft_017_v1
```

生成器不会覆盖已有输出目录；重复实验必须使用新的 `--out-dir`。

## 7. 当前限制

- 只有 `invite_answer_unspecified`，没有举手/起立正例，不能据此评价三类互动；
- 只有课程 017 的前 1200 秒，不是完整课程事件级标注；
- 没有学生应答结束时间，`end_ms` 只能作为待修正的片段边界；
- 没有事件级 P/R，本文件不产生任何验收指标；
- 本批全部为候选草稿，必须由用户或标注人确认后才能冻结。

## 8. 下一步

已基于 `threshold_0ms.csv` 生成人工复核表和冻结工具，流程见
`docs/06-审计/parallel-事件级复核流程.md`。复核完成后运行 `scripts/freeze_event_labels.py`
生成 `data/labels/017_events_frozen.csv`，再用 `scripts/evaluate_events.py` 计算事件级 P/R。
