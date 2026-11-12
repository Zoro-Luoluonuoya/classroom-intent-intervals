# 基于实时语音的课堂互动意图区间识别

从连续课堂语音中识别教师发起的互动意图，并输出与原始音频对齐的时间区间，供后续举手、起立分析使用。

当前已打通「原始音频 → PCM → 流式 ASR → 意图分析 → 事件区间 → 持久化/查询」全链路：PCM 解码、流式识别、候选/终稿双轨、事件状态机、SQLite 持久化、检查点恢复和查询 CLI。意图侧主通道为豆包网关 `doubao-seed-2-0-lite-260428`（OpenAI 兼容接口，关闭 reasoning），保留希沃平台 NLP 作为可切换兜底；同时保留规则基线用于预筛和降级。数据范围为 `data/raw/` 中全部 17 节课程。

当前进度：001–016 16 门均有 completed manifest；本批次 12 completed + 4 续跑 skipped，0 失败，017 整课完成；190 项单测通过；001 前 3 分钟 live 演示可复现。017 全课开发口径（34 标注窗口）v14 为 P 96.9% / R 91.2%，豆包为 P 93.55% / R 85.29%；008 冻结后的无偏盲审为 P 0% / R 0%，失败点在事件切分粒度，**不能据此宣称跨课质量达标**。**另：010、013 两节为英语授课，中文门控与 Prompt 整类失效（人工抽听分别 13/22 条作答邀请未识别），已剔出识别质量分母；因此跨课质量结论仅对 15 门中文课成立。**&#8203; 完整现状见 `docs/05-验收与交付/进展汇报.md`。

## 快速验证

```bash
python3 -m classroom_intent run \
  --fixture tests/fixtures/demo_course.json \
  --run-root data/runs
```

输出三类事件，并验证跨片段合并、重复片段抑制、结束补全和课程结束收口。

```bash
python3 -m unittest discover -s tests -v
```

真实课程端到端（1 倍速；前 3 分钟）：

```bash
python3 scripts/run_course.py --seq 001 --max-duration-ms 180000 --speed 1.0 --analyzer nlp
```

`manifest.timing` 会记录首候选、首终稿的音频时间和本地耗时。真实 ASR 需要 `.env` 中的凭据，模板见 `.env.example`。

按时间点或时间范围查询互动区间：

```bash
python3 -m classroom_intent lookup \
  --course course_demo \
  --run-root data/runs \
  --at-ms 5000

python3 -m classroom_intent lookup \
  --course course_demo \
  --run-root data/runs \
  --range 14000-18000
```

无匹配结果时退出码为 `3`，输入错误为 `2`。

课程 017 的可复现示例（v10 确定性重放，不调用 ASR）：

```bash
python3 scripts/replay_decisions.py \
  --decisions data/labels/017_decisions_v8.jsonl \
  --out data/replay/017_split_v10 \
  --postfilter

python3 -m classroom_intent lookup \
  --course e09248d0663b4773a3c2c24a599dfe7c \
  --run-root data/replay/017_split_v10/fsm \
  --at-ms 260000
```

输出核心字段：

```json
{"intent_types": ["invite_stand_answer"], "start_ms": 254840, "end_ms": 271820, "status": "closed_superseded"}
```

含义：输入 260.0s 这个“学生起立/被点名”的时间点，返回覆盖它的站立作答互动区间 254.84–271.82s。

## 数据质检与批处理

```bash
# 核对 17 节课的 MD5、时长、采样率、声道和编码
python3 scripts/check_audio.py --markdown docs/06-审计/data-qc-2026-11-10.md

# 只生成计划，不调用 ASR
python3 -m classroom_intent batch --dry-run

# 真实批处理：2 路并发，默认跑全部课程
python3 -m classroom_intent batch --concurrency 2 --analyzer nlp

# 只跑指定课程、每课只取前 90 秒做烟测
python3 -m classroom_intent batch   --run-root data/runs/s3_smoke --concurrency 2 --seq 001,002   --max-duration-ms 90000 --analyzer nlp
```

批处理计划写入 `<run-root>/batch_plan.json`，汇总写入 `<run-root>/batch_manifest.json`，每门课仍有独立目录。`--max-duration-ms` 的烟测结果 manifest 也是 `completed`，不要与全量结果共用 `--run-root`，否则续跑会跳过。

```bash
# 用已保存的稳定片段离线回放，不调用 ASR；可切换门控 v1/v2/v3
python3 scripts/replay_segments.py   --segments data/runs/s3_full_017/<course>/segments.jsonl   --gate v3 --out data/replay/017_gatev3 --fsm --quiet
```

模型门控与 Prompt 版本由 `.env` 的 `SEEWO_LLM_GATE_VERSION`、`SEEWO_LLM_PROMPT_VERSION` 控制，默认 `v3` / `nlp-intent-v3`。

## 课程输出

每门课写入独立目录 `data/runs/<course_id>/`：

- `manifest.json`：课程状态、音频水位、事件数和尾部处理情况；
- `segments.jsonl`：每个片段的最新版本（收口时导出）；
- `segment_revisions.jsonl`：候选→终稿的片段修订历史；
- `events.jsonl`：每个事件的最新结果；
- `event_revisions.jsonl`：事件修订历史；
- `errors.jsonl`：结构化失败记录；
- `checkpoint.json`：断点与当前开放事件；
- `state.sqlite3`：课程级持久化状态。

原始音频位于 `data/raw/`，处理过程只读，不覆盖源文件。

ASR 凭据配置模板见 `.env.example`，说明见 `docs/05-验收与交付/配置说明.md`。`.env` 只保存在本机，不提交到仓库。
ASR 联调过程与历史阻塞项汇总在 `docs/90-归档/阻塞清单-ASR接入.md`（含 ticket 鉴权、音频格式、模型选择）。

真实 ASR 需要 WebSocket 客户端依赖：`python3 -m pip install -r requirements.txt`。仅跑 fake/ mock 链路不需要安装，单测只用标准库。

## 边界

- 不实现视觉识别；
- 不使用人工转写替代 ASR；
- 不训练 ASR 或意图模型；
- 三类事件之外的讲解、自问自答和纪律管理不作为目标输出。

工程口径以 `docs/01-方案/spec.md` 为准。
