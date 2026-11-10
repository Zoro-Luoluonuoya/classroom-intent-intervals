# 人工标注目录

验收要求使用“事先固定”的人工标注样本。标注在系统评估前冻结，不再根据模型输出修改。

建议每个标注事件至少包含：

```json
{
  "course_id": "course_01",
  "intent_type": "invite_hand_raise",
  "start_ms": 123000,
  "end_ms": 138500,
  "evidence_text": "会的同学请举手回答",
  "end_status": "completed"
}
```

三类 `intent_type` 的暂定代码：

- `invite_hand_raise`：明确邀请举手
- `invite_stand_answer`：明确要求起立作答
- `invite_answer_unspecified`：未指定动作的作答邀请

标注口径、区间边界和抽样课程在 `docs/spec.md` 中拍板后再写入本目录。

## 当前草稿

`017_0-600s_draft.csv` 是课程 017 前 10 分钟的标注草稿：

- `v2_candidate` / `v3_candidate` 是系统建议，不是人工标签；
- 人工只需填写 `human_is_event`（1/0）和 `human_intent_types`（可多值，英文分号分隔）；
- 冻结后不再根据模型输出修改，评估脚本只读 `human_*` 列；
- 同一事件可能跨多个片段，事件区间以人工合并后的起止为准，`note` 可写合并/拆分说明。

## 017 前 10 分钟复核材料

- `017_0-600s_draft.csv`：51 个片段的完整草稿；`proposal_*` 是建议答案，`human_*` 仍为空。
- `017_0-600s_review.csv` / `.md`：只含 23 条需要人工确认的记录（18 条提案事件、3 条系统误报、2 条边界）。
- `017_0-600s_metrics.json`：基于建议答案的临时指标，**人工确认前不作为验收结果**。

## 已冻结样本

- `017_0-600s_frozen.csv`：课程 017 前 10 分钟，`human_*` 已由用户复核并冻结；51 个片段，18 个正例。
- `017_0-600s_eval_v2.json` / `017_0-600s_eval_v3.json`：由 `scripts/evaluate_labels.py` 生成的片段级 TP/FP/FN。
- 评估口径见 `docs/S4-标注冻结-017-10min.md`。

## 017 留出集（待冻结）

- `017_600-1200s_draft.csv`：49 个片段，`proposal_*` 为建议答案，`human_*` 仍为空。
- `017_600-1200s_review.md`：只需复核 10 条边界；其余 39 条按提案暂定。
- 该段用于验证 v3/v4 是否泛化，不参与 0–600 秒调参。

## 017 留出集（已冻结）

- `017_600-1200s_frozen.csv`：49 个片段，20 个正例；用户确认 10 条边界，`1194.9 s` 按仪式性提问排除。
- `017_600-1200s_eval_v3.json` / `..._v4.json`：留出集指标，v3 为 P=73.7%/R=70.0%，v4 为 P=83.3%/R=75.0%。
- 结论见 `docs/S4-留出集-017-600-1200s.md`。
