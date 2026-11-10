# 并行 sidecar B：验收矩阵

日期：2026-11-10  
角色：旁路并行 worker B  
范围：只读检查、验收证据盘点；**不启动真实 ASR、WebSocket、NLP 或批量回放**。  
当前主线程：`s3_full_017_decoupled` 已 `completed`；只读复盘见 `docs/parallel-017-decoupled复盘.md`。本文件不把这次单课完成当成 17 课验收。

## 1. 证据等级

| 等级 | 含义 | 能否写进验收结论 |
| --- | --- | --- |
| A：实测验收证据 | 17 课完整运行、冻结事件级标注、完整延迟统计均满足规定条件 | 可以写“达标” |
| B：局部实测证据 | 单课、短音频、旧配置或片段级结果 | 只能写“已验证该局部”，不能外推为总体验收 |
| C：工具/单测证据 | 评估脚本、状态机、恢复和隔离测试存在 | 只能证明能力已实现，不能证明质量或延迟达标 |
| D：计划/估算 | 公式、假设和排期 | 只能标“估算”，不能写成实测 |

## 2. 主验收矩阵

| # | 验收要求 | 当前已有证据/工具 | 明确缺口 | 可复现命令 | 现在可否宣称 |
| --- | --- | --- | --- | --- | --- |
| A1 | 17 节课均从原始音频开始，实际调用 ASR，完成互动分析和区间输出 | `data/raw/audio_index.csv` 有 17 门课；`scripts/run_course.py` 与 `classroom_intent batch` 已接真实 ASR/NLP；新 `s3_full_017_decoupled` 完成 017（7 个最终事件）；2 路 90 秒烟测完成 | 17 课全量没有跑完；新完成只有 017 一门；`s3_full_017_refine` 曾在 `421480ms` 失败 | `python3 -m classroom_intent batch --dry-run` 核对 17 课；全量命令只能在主线程空闲时、用独立 run-root 执行 | **否** |
| A2 | 列出处理失败、数据缺失和课程尾部未处理 | manifest、`errors.jsonl`、`checkpoint.json` 和 `batch_manifest.json` 都有字段；新 017 `tail_unprocessed_ms=0`、`errors.jsonl` 为空；旧失败运行也保留了错误 | 没有 17 课汇总；旧失败 manifest 的 `last_processed_audio_ms=0` 与 checkpoint 的 `421480` 不一致，失败水位字段仍需修；不能证明 17 课尾部都为零 | `python3 scripts/latency_summary.py --run-root data/runs/s3_full_017_decoupled`；对比旧失败 run 的 manifest/checkpoint | **否；单课尾部已验证，全量否** |
| A3 | 在事先固定的音频人工标注样本上，Precision ≥ 90%、Recall ≥ 85% | 已有片段级冻结样本：开发集 0–600 秒 18 个正例，留出集 600–1200 秒 20 个正例；`scripts/evaluate_labels.py` 可复算；当前默认配置片段级合并结果为 TP=33、FP=3、FN=5、P=91.7%、R=86.8% | 这是**片段级**，不是事件级；样本只有 `invite_answer_unspecified`；事件区间未做 IoU 验收 | `python3 scripts/evaluate_labels.py --labels data/labels/017_600-1200s_frozen.csv --pred data/replay/017_shortg3_p3_refine2/replay.jsonl` | **否**；只能写“片段级局部结果” |
| A4 | 分别统计三类互动的正确、误报、漏报，并附具体案例 | `data/labels/017_0-600s_metrics.json` 和 `docs/S4-门控对比-017.md` 有片段级 TP/FP/FN、误报和漏报案例；`scripts/evaluate_events.py` 已支持按意图类型分组 | 三类中没有 `invite_hand_raise`、`invite_stand_answer` 的正例；现有 38 个正例全部是未指定动作；事件级案例未形成 | 片段级：`python3 scripts/evaluate_labels.py --help`；事件级：需要先创建事件级冻结 CSV，再运行 `scripts/evaluate_events.py` | **否** |
| A5 | 事件输出课程标识、互动类型、起止时间、识别依据和结束状态；时间与原始音频对齐；同事件不重复 | `classroom_intent/models.py`、`store.py`、`fsm.py` 及 S1 测试覆盖事件字段、修订和去重；新 017 完整 `events.jsonl` 有 7 个最终事件，含 `course_id`、`intent_types`、起止时间、`status` 和 `evidence` | 仍没有事件级人工区间来验证“对齐”和“重复”；事件级 P/R 未做 | 查看 `data/runs/s3_full_017_decoupled/.../events.jsonl`；运行 S1/dual-track 单测 | **字段与功能可宣称；事件级验收否** |
| A6 | 识别到意图先输出结果，互动结束后补全同一事件区间 | 状态机、`open`/`closed_*` 状态和 `revision` 已有单测；新 017 完整跑完成，7 个最终事件收口到 `closed_*`，`active_event_id=null` | 没有事件级人工区间核对“补全后的完整区间”是否正确 | `python3 -m unittest tests.test_s1_skeleton tests.test_pipeline_decoupling -v`；查看新 events/checkpoint | **流程可宣称；区间质量否** |
| A7 | 处理跨音频片段、重复输入、中断恢复和课程结束 | `test_asr_stream.py` 覆盖重连、回退和水位去重；`test_s1_skeleton.py` 覆盖 partial 恢复；`test_course_runner.py` 覆盖失败尾部记录；新 017 解耦版完整完成，tail=0、连接 1 次 | 解耦后的失败路径仍有队列哨兵风险（见 `docs/parallel-线程解耦审查.md`）；新 017 跑通不等于失败恢复已被证明 | `python3 -m unittest tests.test_asr_stream tests.test_s1_skeleton tests.test_course_runner -v`；合成失败用例见审查文档 | **正常路径可宣称；失败路径否** |
| A8 | 不同课程数据互不影响，单课失败可继续，失败原因可查 | `classroom_intent/batch.py` 按课程独立目录和 SQLite；`test_batch.py` 覆盖并发、失败汇总和断点跳过；2 路 90 秒烟测无互相覆盖；新 017 运行目录独立 | 没有 17 课并发实测；旧失败 manifest 水位与 checkpoint 不一致，失败水位可靠性待修 | `python3 -m unittest tests.test_batch -v`；检查 `batch_manifest.json` 的 failures | **仅单测/短烟测，不可宣称全量** |
| A9 | 输入举手或起立事件时间，能查到对应互动区间 | `lookup` CLI 和单测存在；旧 017 数据实际可查到事件：`--at-ms 330000` 返回 `326060–361000ms` | 旧事件类型是 `invite_answer_unspecified`，不是举手/起立；该命令只证明查询功能，不证明三类识别 | `python3 -m classroom_intent lookup --course e09248d0663b4773a3c2c24a599dfe7c --run-root data/runs/s3_full_017 --at-ms 330000` | **查询功能可宣称；三类样本验收仍否** |
| A10 | 至少一节完整课程按 1 倍速输入，首次结果输出延迟 P95 ≤ 30 秒 | 新 `s3_full_017_decoupled` 完整 1 倍速完成，最终事件 7 个、tail=0、errors 空；最终事件 P50/P95/max=18.72/40.08/40.08 秒；全部 timing 10 个，P95 同为 40.08 秒 | 最终事件样本仅 7 个，低于工具要求的 20 个；P95=40.08 秒超过 30 秒；不能宣称实时性达标 | `python3 scripts/latency_summary.py --run-root data/runs/s3_full_017_decoupled` | **否；实测未达标** |
| A11 | 分别记录 ASR、模型和整体耗时，待处理数据不持续堆积 | `manifest.json` 有 `timing`、`analyzer_stats`、`pipeline_stats`；NLP 有调用/缓存/降级统计；`latency_summary` 汇总总延迟 | 当前 `event_timings` 只有 `evidence_end_ms`、`output_wall_ms`、`latency_ms`，没有按事件分别保存 `asr_lag` 和 `model_latency`；这不能满足“分别记录”的逐事件验收口径 | 先查 `event_timings` 字段；实现补埋点后再统计，不能只拿总延迟代替 | **否** |
| A12 | Prompt 优化，并至少完成一项工程或业务规则改进；用相同素材对比前后结果 | `nlp-intent-v2/v3/v4`、门控 v1/v2/v3、仪式性/齐说过滤、二遍召回均有记录；`docs/S4-门控对比-017.md` 有片段级前后对比 | 对比仍是片段级且只有一类正例；缺少事件级同素材对比；不能把 91.7%/86.8% 当作最终验收 | 同 A3；事件级对比需先冻结事件标注，再固定 run-root 和 prediction 对比 | **改进实验可宣称；验收效果否** |
| A13 | 不实现视觉识别；不使用人工转写替代 ASR | 代码边界和 spec 明确不读取视觉；运行链路使用真实 ASR adapter；标注只用于评估 | 需要在最终报告中明确“未做视觉识别”是边界，不是遗漏；不能用片段标注替代 ASR 转写 | 查 `docs/spec.md` 和 ASR 运行清单 | **边界可宣称；不影响其余验收项仍否** |

## 3. 现在最关键的证据缺口

### 3.1 017 的失败与修复状态

`data/runs/s3_full_017_refine/e09248d0663b4773a3c2c24a599dfe7c/` 的失败记录：

- `checkpoint.json`：`last_processed_audio_ms=421480`，`status=failed`；
- `manifest.json`：`status=failed`，错误为 `AsrReconnectError: ASR 连接重试 3 次仍失败，课程需整课重跑：包间隔超过 6 秒`；
- 同一 manifest 却写着 `last_processed_audio_ms=0`、`tail_unprocessed_ms=2032832`，与 checkpoint 不一致。

这说明失败原因至少已经落盘，但“最后处理位置”和“尾部未处理量”不能直接作为最终可信报告。主线程提交的 `9d90549` 把 ASR 流和分析解耦；新的 `s3_full_017_decoupled` 已在 1 倍速下完整跑完，`status=completed`、`tail_unprocessed_ms=0`、`errors.jsonl` 为空、队列高水位 2。这个结果证明“正常分析负载不再阻塞 ASR 发送”在本课成立，但不能证明所有失败路径都已安全，详见 `docs/parallel-线程解耦审查.md`。

### 3.2 质量指标的准确口径

当前可引用的片段级数字（来自 `docs/S4-门控对比-017.md` 和 `data/labels/*_eval_refine2.json`）：

| 集合 | 正例 | TP | FP | FN | Precision | Recall |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 开发集 0–600 秒 | 18 | 16 | 2 | 2 | 88.9% | 88.9% |
| 留出集 600–1200 秒 | 20 | 17 | 1 | 3 | 94.4% | 85.0% |
| 合并 | 38 | 33 | 3 | 5 | 91.7% | 86.8% |

该表的限制必须同时写出：

- 单位是 ASR 片段，不是事件区间；
- 38 个正例全部是 `invite_answer_unspecified`；
- 没有举手、起立正例，不能报告三类各自的 P/R；
- “合并片段级达标”不等于“事件级验收达标”。

### 3.3 实时性

新 `data/runs/s3_full_017_decoupled` 的完整课程有 10 个 timing、7 个最终事件；`scripts/latency_summary.py` 输出最终事件 P50=`18.72s`、P95=`40.08s`、最大=`40.08s`，全部 timing 的 P95 也是 `40.08s`。最终事件样本只有 7 个，低于工具的 20 个门槛，且 P95 超过 30 秒，所以只能写“实测未达标”，不能写通过。

当前 `event_timings` 的字段还不够：

```json
{"event_id": "...", "evidence_end_ms": 39340, "output_wall_ms": 43572, "latency_ms": 4232}
```

它记录的是总延迟，不是 spec 3.3 要求的逐事件 `asr_lag` 与 `model_latency` 分项。实时性验收前需要补齐埋点，并在新完整课程上重新统计；本次只能给出总延迟的诚实结果。

## 4. 最小闭环顺序

1. 新 `s3_full_017_decoupled` 已完成；下一步只读核对它的 manifest/checkpoint/events，并保留当前结果作为新基线，不要重跑覆盖。
2. 用新完整 017 生成事件级人工区间草稿，人工冻结后才运行 `scripts/evaluate_events.py`。
3. 用同一份事件级冻结样本比较 prompt/规则改动前后的 TP/FP/FN 和区间误差。
4. 再用新完整 017 运行 `scripts/latency_summary.py`；样本不足 20 个时只报告“样本不足”，不写 P95 达标。
5. 完成 2 路和 3 路小批并发验证后，才进行 17 课全量；全量完成后补齐失败、缺失和尾部未处理清单。
6. 最后执行 `lookup` 示例和 `python3 -m unittest discover -s tests -v`、`sh scripts/verify.sh`，把命令和末行输出写入验收报告。

## 5. 结论

当前可写的诚实状态是：**核心契约、查询、片段级实验和评估工具已有基础；017 解耦版完整跑已通过正常路径，但 17 课全量、事件级质量、三类样本、完整课程实时性和 ASR/模型分项延迟尚未闭环。** 本次 017 的最终事件 P95=40.08s（7 个事件）超过 30s，不能写达标。
