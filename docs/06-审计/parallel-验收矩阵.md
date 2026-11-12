# 并行 sidecar B：验收矩阵

日期：2026-11-10  
角色：旁路并行 worker B  
范围：只读检查、验收证据盘点；**不启动真实 ASR、WebSocket、NLP 或批量回放**。  
当前主线程：`s3_full_017_final` 已 `completed`（28 个最终事件、P95=5.02s）；只读核对见 `docs/06-审计/parallel-017-final核对.md`。本文件不把这次单课完成当成 17 课验收。

> 历史快照（2026-11-10 晚）：下文所有“当前”均指当时，不是 2026-11-11 17:45 的现状。后续已完成 001–016 全量、017 整课、事件级标注与 008 盲审；当前汇总以 `docs/05-验收与交付/进展汇报.md` 为准。本文保留作验收方法的证据分级记录，不再作为最新验收矩阵。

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
| A1 | 17 节课均从原始音频开始，实际调用 ASR，完成互动分析和区间输出 | `data/raw/audio_index.csv` 有 17 门课；`scripts/run_course.py` 与 `classroom_intent batch` 已接真实 ASR/NLP；`s3_full_017_final` 完成 017（157 片段、152 稳定片段、28 个最终事件）；2 路 90 秒烟测完成 | 17 课全量没有跑完；完整跑通只有 017 一门；`s3_full_017_refine` 曾在 `421480ms` 失败 | `python3 -m classroom_intent batch --dry-run` 核对 17 课；全量命令只能在主线程空闲时、用独立 run-root 执行 | **否** |
| A2 | 列出处理失败、数据缺失和课程尾部未处理 | manifest、`errors.jsonl`、`checkpoint.json` 和 `batch_manifest.json` 都有字段；`s3_full_017_final` 的 `tail_unprocessed_ms=0`、`errors.jsonl` 为空、`last_processed_audio_ms=2032832` 与音频时长一致；旧失败运行也保留了错误 | 没有 17 课汇总；旧失败 manifest 的 `last_processed_audio_ms=0` 与 checkpoint 的 `421480` 不一致；代码虽已改为从 state 读取失败水位，但尚未用失败重跑验证；失败路径仍缺 `pipeline_stats` | `python3 scripts/latency_summary.py --run-root data/runs/s3_full_017_final`；对比旧失败 run 的 manifest/checkpoint | **否；单课尾部已验证，全量否** |
| A3 | 在事先固定的音频人工标注样本上，Precision ≥ 90%、Recall ≥ 85% | 已有片段级冻结样本：开发集 0–600 秒 18 个正例，留出集 600–1200 秒 20 个正例；`scripts/evaluate_labels.py` 可复算；当前默认配置片段级合并结果为 TP=33、FP=3、FN=5、P=91.7%、R=86.8% | 这是**片段级**，不是事件级；样本只有 `invite_answer_unspecified`；事件区间未做 IoU 验收 | `python3 scripts/evaluate_labels.py --labels data/labels/017_600-1200s_frozen.csv --pred data/replay/017_shortg3_p3_refine2/replay.jsonl` | **否**；只能写“片段级局部结果” |
| A4 | 分别统计三类互动的正确、误报、漏报，并附具体案例 | `data/labels/017_0-600s_metrics.json` 和 `docs/03-实验记录/S4-门控对比-017.md` 有片段级 TP/FP/FN、误报和漏报案例；`scripts/evaluate_events.py` 已支持按意图类型分组 | 三类中没有 `invite_hand_raise`、`invite_stand_answer` 的正例；现有 38 个正例全部是未指定动作；事件级案例未形成 | 片段级：`python3 scripts/evaluate_labels.py --help`；事件级：需要先创建事件级冻结 CSV，再运行 `scripts/evaluate_events.py` | **否** |
| A5 | 事件输出课程标识、互动类型、起止时间、识别依据和结束状态；时间与原始音频对齐；同事件不重复 | `classroom_intent/models.py`、`store.py`、`fsm.py` 及 S1 测试覆盖事件字段、修订和去重；`s3_full_017_final` 的 `events.jsonl` 有 28 个最终事件，含 `course_id`、`intent_types`、起止时间、`status` 和 `evidence`；152 个稳定片段与 pacer 逐条一致 | 仍没有事件级人工区间来验证“对齐”和“重复”；同一稳定 ASR 下 28 vs 29 的事件边界差异尚未修复，不能证明可复现 | 查看 `data/runs/s3_full_017_final/.../events.jsonl`；运行 S1/dual-track 单测 | **字段与功能可宣称；事件级验收否** |
| A6 | 识别到意图先输出结果，互动结束后补全同一事件区间 | 状态机、`open`/`closed_*` 状态和 `revision` 已有单测；`s3_full_017_final` 完整跑完成，28 个最终事件收口到 `closed_*`，`active_event_id=null` | 没有事件级人工区间核对“补全后的完整区间”是否正确；候选被撤回后前事件结束状态不恢复，已发现 `closed_superseded` 误留 | `python3 -m unittest tests.test_s1_skeleton tests.test_pipeline_decoupling -v`；查看 final events/checkpoint | **流程可宣称；区间质量否** |
| A7 | 处理跨音频片段、重复输入、中断恢复和课程结束 | `test_asr_stream.py` 覆盖重连、回退和水位去重；`test_s1_skeleton.py` 覆盖 partial 恢复；`test_course_runner.py` 覆盖失败尾部记录；`s3_full_017_final` 完整完成，tail=0、连接 1 次、积压 0 | 解耦后的失败路径仍有队列哨兵风险（见 `docs/06-审计/parallel-线程解耦审查.md`）；候选撤回后的状态恢复仍未覆盖；正常跑通不等于失败恢复已被证明 | `python3 -m unittest tests.test_asr_stream tests.test_s1_skeleton tests.test_course_runner -v`；合成失败用例见审查文档 | **正常路径可宣称；失败路径否** |
| A8 | 不同课程数据互不影响，单课失败可继续，失败原因可查 | `classroom_intent/batch.py` 按课程独立目录和 SQLite；`test_batch.py` 覆盖并发、失败汇总和断点跳过；2 路 90 秒烟测无互相覆盖；`s3_full_017_final` 运行目录独立 | 没有 17 课并发实测；旧失败 manifest 水位与 checkpoint 不一致；失败路径仍不写 `pipeline_stats` | `python3 -m unittest tests.test_batch -v`；检查 `batch_manifest.json` 的 failures | **仅单测/短烟测，不可宣称全量** |
| A9 | 输入举手或起立事件时间，能查到对应互动区间 | `lookup` CLI 和单测存在；旧 017 数据实际可查到事件：`--at-ms 330000` 返回 `326060–361000ms` | 旧事件类型是 `invite_answer_unspecified`，不是举手/起立；该命令只证明查询功能，不证明三类识别 | `python3 -m classroom_intent lookup --course e09248d0663b4773a3c2c24a599dfe7c --run-root data/runs/s3_full_017 --at-ms 330000` | **查询功能可宣称；三类样本验收仍否** |
| A10 | 至少一节完整课程按 1 倍速输入，首次结果输出延迟 P95 ≤ 30 秒 | `s3_full_017_final` 完整 1 倍速完成：音频 2032.83s、墙钟 2033.86s、tail=0、errors 空、28 个最终事件；最终事件 P50/P95/max=1.07/5.02/8.30 秒；全部 36 个 timing P95=5.02 秒；8 个被撤回候选已排除 | 只有 017 一门；“28 vs 29”说明事件边界尚不可复现；ASR 分项口径仍有下界限制（见 A11）；不能写成 17 课实时性全部达标 | `python3 scripts/latency_summary.py --run-root data/runs/s3_full_017_final` | **是（仅课程 017 整体 P95 达标）；全量否** |
| A11 | 分别记录 ASR、模型和整体耗时，待处理数据不持续堆积 | `manifest.json` 有 `event_timings`，包含 `asr_ready_wall_ms`、`queue_wait_ms`、`model_latency_ms`、`post_analysis_ms`、`total_latency_ms`；`data/qc/latency_breakdown_017.json` 复算后 28 个最终事件闭合；队列高水位 2、结束积压 0 | `final` 的 manifest 使用旧 `queue_wait` 公式，P95 虚高到约 24.8s，必须用复算文件；`asr_latency_ms` 用 `setdefault` 记录首个 partial 到达时间，24/28 个事件被截断为 0，不是完整 ASR 处理耗时；严格分项验收仍缺“触发修订到达/发送时间” | 查 `data/qc/latency_breakdown_017.json`；不要直接引用 manifest 旧 `queue_wait_ms` | **部分满足；ASR 分项口径未达标** |
| A12 | Prompt 优化，并至少完成一项工程或业务规则改进；用相同素材对比前后结果 | `nlp-intent-v2/v3/v4`、门控 v1/v2/v3、仪式性/齐说过滤、二遍召回均有记录；`docs/03-实验记录/S4-门控对比-017.md` 有片段级前后对比 | 对比仍是片段级且只有一类正例；缺少事件级同素材对比；不能把 91.7%/86.8% 当作最终验收 | 同 A3；事件级对比需先冻结事件标注，再固定 run-root 和 prediction 对比 | **改进实验可宣称；验收效果否** |
| A13 | 不实现视觉识别；不使用人工转写替代 ASR | 代码边界和 spec 明确不读取视觉；运行链路使用真实 ASR adapter；标注只用于评估 | 需要在最终报告中明确“未做视觉识别”是边界，不是遗漏；不能用片段标注替代 ASR 转写 | 查 `docs/01-方案/spec.md` 和 ASR 运行清单 | **边界可宣称；不影响其余验收项仍否** |

## 3. 现在最关键的证据缺口

### 3.1 017 的失败与修复状态

`data/runs/s3_full_017_refine/e09248d0663b4773a3c2c24a599dfe7c/` 的失败记录：

- `checkpoint.json`：`last_processed_audio_ms=421480`，`status=failed`；
- `manifest.json`：`status=failed`，错误为 `AsrReconnectError: ASR 连接重试 3 次仍失败，课程需整课重跑：包间隔超过 6 秒`；
- 同一 manifest 却写着 `last_processed_audio_ms=0`、`tail_unprocessed_ms=2032832`，与 checkpoint 不一致。

这说明失败原因至少已经落盘，但“最后处理位置”和“尾部未处理量”不能直接作为最终可信报告。主线程提交的 `9d90549` 把 ASR 流和分析解耦，`3cf6b7c` 修复了长跑发送节拍漂移；`s3_full_017_pacer` 与 `s3_full_017_final` 均已 1 倍速完整跑完，`status=completed`、`tail_unprocessed_ms=0`、`errors.jsonl` 为空。`final` 的队列高水位为 2、结束时积压为 0。这个结果证明“正常分析负载不再阻塞 ASR 发送”在本课成立，但不能证明所有失败路径都已安全，详见 `docs/06-审计/parallel-线程解耦审查.md` 和 `docs/06-审计/parallel-017-final核对.md`。

### 3.2 质量指标的准确口径

当前可引用的片段级数字（来自 `docs/03-实验记录/S4-门控对比-017.md` 和 `data/labels/*_eval_refine2.json`）：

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

`data/runs/s3_full_017_final` 是当前有效的课程 017 实时性证据。完整课程 1 倍速输入：音频 `2,032.83s`、墙钟 `2,033.86s`、`tail_unprocessed_ms=0`、`errors.jsonl` 为空、ASR 连接 1 次、152 个稳定片段、28 个最终事件。`scripts/latency_summary.py` 输出最终事件 P50/P95/max=`1.07s / 5.02s / 8.30s`，全部 36 个 timing 的 P95 也是 `5.02s`；8 个被撤回候选已从最终事件统计中排除。

因此可以写：**课程 017 单课的首次结果输出总体 P95 满足 ≤30 秒**。不能写：17 课全部达标；也不能写事件识别质量达标。

`event_timings` 现在已有 `asr_ready_wall_ms`、`analyze_started_wall_ms`、`analyze_finished_wall_ms`、`queue_wait_ms`、`model_latency_ms`、`post_analysis_ms` 和 `total_latency_ms`。但仍有两个口径问题：

1. `s3_full_017_final` 的 manifest 写于 `bb9f5b4` 之前，`queue_wait_ms` 用的是 `analyze_started - asr_ready`，会把 ASR partial 到达前的等待算进排队，P95 虚高到约 `24.8s`；复算文件 `data/qc/latency_breakdown_017.json` 使用 `analyze_started - max(asr_ready, evidence_end)`，排队 P95 为 `1192ms`，应引用复算值。
2. `asr_latency_ms` 通过 `TimingAsr.segment_arrival_wall_ms.setdefault(segment_id, wall)` 取该片段第一次 partial 到达时间；事件实际使用的常是后续 stable 修订。28 个最终事件中 24 个该字段为 0，因此它只能说明“ASR 相对原始音频结束时间的迟到量/下界”，不是完整 ASR 处理耗时。严格满足“分别记录 ASR、模型和整体耗时”还需要记录触发修订的到达时间与对应音频包发送时间。

`s3_full_017_pacer` 的 29 个事件与 `final` 的 28 个事件使用同一份 152 个稳定片段；差异来自候选事件撤回与合并时序，详见 `docs/06-审计/parallel-017-final核对.md`。事件数不是质量指标，也不能反向推翻实时性统计。

## 4. 最小闭环顺序

1. `s3_full_017_final` 已完成并只读核对；保留它作为 017 单课基线，不要用同目录重跑覆盖。
2. 以 `data/parallel/event_label_draft_017_v1/threshold_0ms.csv` 的 34 个候选为起点，人工确认事件区间和 `end_ms`，冻结为正式事件级 CSV 后才运行 `scripts/evaluate_events.py`。
3. 用同一份事件级冻结样本比较 prompt/规则改动前后的 TP/FP/FN 和区间误差。
4. 用 `s3_full_017_final` 运行 `scripts/latency_summary.py`；单课 28 个最终事件已达样本门槛，P95 通过只代表课程 017。
5. 完成 2 路和 3 路小批并发验证后，才进行 17 课全量；全量完成后补齐失败、缺失和尾部未处理清单。
6. 修复“候选撤回后前事件结束状态不恢复”和 ASR 分项计时口径，再补回归测试；修复前不要把 28/29 的事件边界当稳定结果。
7. 最后执行 `lookup` 示例和 `python3 -m unittest discover -s tests -v`、`sh scripts/verify.sh`，把命令和末行输出写入验收报告。

## 5. 结论

历史结论（2026-11-10 晚）：核心契约、查询、片段级实验和评估工具已有基础；课程 017 已完整跑通，单课总体 P95=5.02s（28 个最终事件）满足 ≤30s；但当时 17 课全量、事件级质量、三类样本、事件边界可复现性和 ASR 分项延迟仍未闭环。2026-11-11 后续状态见顶部说明。
