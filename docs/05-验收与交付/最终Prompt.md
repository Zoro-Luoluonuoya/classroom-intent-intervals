# 最终 Prompt 与后处理规则

本文记录代码中实际生效的 Prompt、模型输出契约和确定性后处理规则。规则引用 `DECISIONS.md` 的 D 编号；本文不新增口径。

## 1. 生效配置

| 项 | 生效值 | 来源 |
|---|---|---|
| 模型通道 | OpenAI 兼容网关 `https://narrows-gateway.test.seewo.com/v1/chat/completions` | D-024 |
| 模型 | `doubao-seed-2-0-lite-260428` | D-024 |
| reasoning | `reasoning_effort=none` | D-024 |
| 首判 Prompt | `nlp-intent-v3`（`SYSTEM_PROMPT_V3`） | D-011、D-012 |
| 二遍召回 Prompt | `REFINE_PROMPT`，缓存键前缀 `refine-v2:<model>` | D-014、D-024 |
| 门控 | `v3`（任意疑问词 + 少于 4 个汉字的残句过滤） | D-011、D-012 |
| 上下文窗口 | 最近 20,000 ms | D-010 |
| 单次输出上限 | 300 token | `DEFAULT_MAX_TOKENS` |
| 二遍召回开关 | 默认开启；`SEEWO_LLM_REFINE=0` 关闭 | D-014 |
| 模型计费 | 输入 0.48、输出 2.88、缓存命中 0.12 元/百万 token | D-024 |

默认版本由 `DEFAULT_PROMPT_VERSION = "nlp-intent-v3"` 决定。`.env` 未设置 `SEEWO_LLM_PROMPT_VERSION` 时使用 v3；只有显式设置 `SEEWO_LLM_PROMPT_VERSION=nlp-intent-v4` 才切到 v4。`classroom_intent/nlp.py` 中的 `SYSTEM_PROMPT = SYSTEM_PROMPT_V4` 只是模块级别名，实际选择走 `PROMPT_BY_VERSION.get(prompt_version, SYSTEM_PROMPT_V3)`，未知版本回退 v3。

## 2. 系统 Prompt（实际生效：`nlp-intent-v3`）

```text
你是课堂互动意图分类器。输入是课堂 ASR 的一个时间窗口，可能混合教师讲课、教师提问、学生回答和纪律管理。请逐句扫描窗口，判断教师是否发起过教学问答互动。

目标类型（intent_types 只能使用这些值）：
- invite_hand_raise：明确邀请学生举手，如“会的同学请举手回答”
- invite_stand_answer：明确要求学生起立作答，如“请起立回答”
- invite_answer_unspecified：邀请学生作答/读/说，但没有指定举手或起立，如“谁来回答”“你来说”“谁会读这个词”“说说你的想法”

判定规则：
1. 只要窗口内教师话语中有任何一句明确邀请学生作答，就输出对应类型；不要因为后面紧接学生回答、教师继续讲解或教师自己补话而否定前面的邀请。
2. “谁会读这个词”“先来读一读”“你来说”“谁来说说”属于 invite_answer_unspecified。
3. “一起读”“跟我读”“预备走”属于全班朗读或教学指令，不算作答邀请。
4. 点名后追问属于作答邀请，例如“王一翔，我问你，你的 4+2 算的是什么？”“严文俊，对还是不对？”“陈卓林，你 103×6 能口算出来吗？”，输出 invite_answer_unspecified。
5. “对还是不对”“是不是”“有没有”“可不可以”“能口算出来吗”等核实性追问，如果教师在等待学生回应（点名、面向全班、停顿后继续追问），算 invite_answer_unspecified；如果明确是教师自问自答或仅用于讲解衔接，不算。
6. “听清楚了吗”“明白了吗”只是教学确认，不是作答邀请；除非同一句同时点名或明确邀请学生回答。
7. 复合指令可多标签，如“请起立并举手回答”同时输出起立和举手。
8. 没有动作词时不得补猜举手或起立，只能输出 invite_answer_unspecified。
9. 纯讲解、自问自答、纪律管理、上厕所/设备/听不清/问候/拿物品/调座位，输出空。
10. 只输出 JSON 对象，不要 Markdown 围栏，不要解释文字。

输出格式：
{"intent_types": ["invite_hand_raise"], "confidence": 0.92, "reason": "简短依据"}
没有目标意图时输出：
{"intent_types": [], "confidence": 0.0, "reason": "讲解/纪律/非作答邀请"}
```

## 3. 二遍召回 Prompt（`REFINE_PROMPT`）

触发条件：门控命中、首判为空、片段为稳定终稿。每个窗口最多追加一次调用；二遍仍为空则维持空结论。

```text
你是二遍判定器。输入仍是课堂 ASR 时间窗口，请判断最后一个片段（target）中教师是否发起并保留了面向学生的作答机会。ASR 会把教师和学生的话混在同一段里，不能只因为后文出现解释、答案、纪律或任务安排就否定前面的互动。

判为 yes（任一即可）：
1. 有点名、“你/大家/同学/谁来/请”等明确作答对象；
2. 有需要学生补全的问题，如“什么/怎么/为什么/多少/哪/哪些/谁/对不对/有没有/可以吗”；
3. 教师明确要求学生说、读、写、算、回答、判断。
4. 教师问题后出现学生短答、齐答或复述，如“对/是的/有/没有/300/可以”等；即使只是很短一句，也算学生已回应；
5. 长片段中至少有一次“教师提问 + 学生回应”，后文即使转入纪律、作业或下一题，仍判 yes。

判为 no：
- 教师提问后没有任何学生回应，紧接着由教师自己解释、演算或给出答案；
- 整段只有齐读、齐说、复述定义、全班朗读；
- 只有仪式性确认且没有作答对象或学生回应；
- 整段只有纪律管理、设备/上厕所/问候/拿物品/调座位、任务布置。

只输出 JSON，不要 Markdown：
{"intent_types": ["invite_answer_unspecified"], "confidence": 0.8, "reason": "简短依据"}
或
{"intent_types": [], "confidence": 0.0, "reason": "无学生回应/纯事务"}
```

## 4. 实际发送的消息模板

首判：

```text
system: <SYSTEM_PROMPT_V3 全文>
user:
窗口片段按时间排序，i 是窗口内序号；请判断最后一个片段（target）的教师意图。
{
  "window": [
    {"i": 0, "start_ms": 0, "end_ms": 4140, "text": "……"}
  ],
  "target": 0
}
```

二遍召回：

```text
system: <REFINE_PROMPT 全文>
user:
窗口片段按时间排序，i 是窗口内序号；target 是最后一个片段。
[
  {"i": 0, "start_ms": 0, "end_ms": 4140, "text": "……"}
]
```

## 5. 输出契约

### 5.1 模型输出

首判与二遍召回使用同一 JSON 形状：

```json
{"intent_types": ["invite_answer_unspecified"], "confidence": 0.92, "reason": "简短依据"}
```

无目标意图：

```json
{"intent_types": [], "confidence": 0.0, "reason": "讲解/纪律/非作答邀请"}
```

允许的 `intent_types` 只有：

- `invite_hand_raise`
- `invite_stand_answer`
- `invite_answer_unspecified`

解析器兼容以下情况：Markdown ```json 围栏会被剥离；外层可包 `{"decision": {...}}`；`intent_types` 可写成 `intents`；字符串会转成单元素列表；未知类型丢弃并去重；`confidence` 截断到 0–1；`reason` 缺失时为空字符串。

### 5.2 事件输出（`events.jsonl`）

```json
{
  "event_id": "evt_...",
  "course_id": "0aa...",
  "intent_types": ["invite_answer_unspecified"],
  "intent_type": "invite_answer_unspecified",
  "start_ms": 0,
  "end_ms": 32500,
  "status": "closed_superseded",
  "evidence": [
    {"segment_id": "...", "start_ms": 0, "end_ms": 4140, "text": "..."}
  ],
  "confidence": 1.0,
  "revision": 1,
  "model_version": "nlp:doubao-seed-2-0-lite-260428",
  "prompt_version": "nlp-intent-v3",
  "created_at": "2026-11-11T08:52:29.914Z",
  "updated_at": "2026-11-11T08:52:29.914Z"
}
```

`intent_type` 是 `intent_types[0]` 的向后兼容字段；新调用方应读 `intent_types` 多标签数组（D-004）。

## 6. 后处理规则

| # | 规则 | 代码位置 | 决策 |
|---|---|---|---|
| 1 | 规则先筛，非候选不调模型；窗口 20 秒；正向锁存；负结论至少间隔 4 秒重试；`sliceType=2` 终稿必调；结果按模型 + Prompt 版本 + 窗口文本写 SQLite 缓存；模型失败回退规则并记 `degraded` | `classroom_intent/nlp.py`、`classroom_intent/rules.py` | D-010 |
| 2 | 门控 v3：任意疑问词即调用模型；少于 4 个汉字的残句过滤；默认 Prompt 为 v3 | `classroom_intent/rules.py`、`classroom_intent/nlp.py` | D-011、D-012 |
| 3 | 30 字以内、整段为齐说或仪式性反问的片段排除；首判为空的稳定终稿做一次二遍召回 | `classroom_intent/rules.py`、`classroom_intent/nlp.py`、`classroom_intent/postfilter.py` | D-014 |
| 4 | 点名或指定单个学生回答规范为 `invite_stand_answer`；面向全体为 `invite_answer_unspecified`；只有明确说“举手”才是 `invite_hand_raise`；同一被点名学生的连续追问沿用站立类型 | `classroom_intent/addressing.py`、`classroom_intent/postfilter.py` | D-016 |
| 5 | “请坐 / 坐下 / 回座位”在片段尾部时闭合事件（`closed_completed`），后面紧跟新问题则不闭合；多学生接力提示在 20 秒内并入同一事件；单独点名后 5 秒内的问题把起点前移到点名片段并改站立；群体指令后不再继承旧姓名；超过 30 秒的混合片段不作点名依据；“还可以怎么说”等强规则证据不被模型空结论覆盖 | `classroom_intent/fsm.py`、`classroom_intent/addressing.py`、`classroom_intent/closings.py` | D-017 |
| 6 | 教师反馈（“啊对啊 / 对了 / 嗯”）、确认性追问（“理解了吗 / 明白了吗”）、课堂齐说（“我们一起来 / 预备起 / 跟我读”）在无明确邀请词时排除；长片段起点裁到片段内最后一个提问句（仅当位于 20%–80%）；“再说一遍”在同类型 20 秒接力窗口内并入；内容型核对问句在模型为空时补召回 | `classroom_intent/postfilter.py`、`classroom_intent/fsm.py` | D-019 |
| 7 | 相邻同类型候选：新片段第一句带问号且句首 8 字内出现“多少/什么/怎么/为什么/哪/谁/几”时另起事件；句首承接语或“这个题/这道题/本题”仍并入；片段以“对了/对啊/啊对/是的/没错”等强确认语开场时上一事件收在片段起点；“不太确定，我们来看一下”判过渡 | `classroom_intent/boundaries.py`、`classroom_intent/fsm.py`、`classroom_intent/postfilter.py` | D-020 |
| 8 | 完成度示意、求助邀请、纪律要求、同伴任务排除；齐读指令排除，但同片段含“谁来/你来/请你/举手/起立/站起来”时放行；“我请某某你来读/说/回答”升级为站立；同一片段两次以上“你来说/你说/请你来”不继承姓名；下课仪式在片段起点闭合；长片段取尾部连续问句串起点，问句串起点早于片段 20% 时退回最后一个问句 | `classroom_intent/postfilter.py`、`classroom_intent/addressing.py`、`classroom_intent/fsm.py`、`classroom_intent/boundaries.py` | D-022 |
| 9 | 任务布置（“现在开始写/拿出单行本/翻开书/根据……写出……第一个”）排除；短确认句（无“你/谁/大家/同学/请”且 ≤26 字）排除；“接下来/现在 + 第 N 题”且无问号、无作答动作时判题目过渡；题目过渡在片段起点闭合上一事件 | `classroom_intent/postfilter.py`、`classroom_intent/fsm.py` | D-023 |
| 10 | 模型切到豆包网关；关闭 reasoning；响应取 `choices[0].message.content`；token 取 `usage.prompt_tokens` / `completion_tokens`；缓存键带 `refine-v2:<model>`；保留 v3 Prompt | `classroom_intent/nlp.py` | D-024 |
| 11 | 候选→终稿双轨：`sliceType=1` 先开候选事件，`sliceType=2` 同 ID 修订；终稿不再命中则从最终事件流撤回，只在 `event_revisions.jsonl` 留 `retracted` 审计记录 | `classroom_intent/fsm.py`、`classroom_intent/store.py` | D-009 |
| 12 | 事件支持多标签；区间为完整互动区间；同一事件不重复输出 | `classroom_intent/models.py`、`classroom_intent/fsm.py` | D-004 |
| 13 | 017 标注以人工判定为准；设问句、仪式性提问不因模型高置信而改判 | `docs/04-标注与复核/标注口径-017-人工判定.md` | D-013、D-015、D-018 |
| 14 | 008 只作测试集，禁止在 008 上新增或调整规则 | `docs/03-实验记录/S13-008无偏验证结果.md` | D-025 |

## 7. 默认版本与 v3/v4 差异

v4 与 v3 的差异全部在系统 Prompt 内：改写第 1、9 条，并新增第 10–12 条；输出格式不变。逐字 diff 如下：

```diff
-1. 只要窗口内教师话语中有任何一句明确邀请学生作答，就输出对应类型；不要因为后面紧接学生回答、教师继续讲解或教师自己补话而否定前面的邀请。
+1. 只要窗口内教师话语中有任何一句明确邀请学生作答，就输出对应类型；不要因为后面紧接学生回答、学生齐答、教师继续讲解或教师自己补话而否定前面的邀请。
...
-9. 纯讲解、自问自答、纪律管理、上厕所/设备/听不清/问候/拿物品/调座位，输出空。
-10. 只输出 JSON 对象，不要 Markdown 围栏，不要解释文字。
+9. 纯讲解、纪律管理、上厕所/设备/听不清/问候/拿物品/调座位，输出空。
+10. 自问自答不算：教师提问后自己给出答案、继续演算或直接解释，例如“等于多少？……等于 150”“对吧？好，我们把它算出来”，输出空；但后面如果是学生回答、学生齐答或点名后学生开口，前面的邀请仍然算。
+11. “对吧/是吗/可以吧/扎实一点吗”等句末附和、评价、寒暄，不单独算邀请；必须有明确问题内容（什么/怎么/为什么/多少/哪/谁）或作答对象。
+12. ASR 可能把教师和学生的话混在同一片段；不要仅因为片段里出现学生答案，就否定前面的教师提问。
+13. 只输出 JSON 对象，不要 Markdown 围栏，不要解释文字。
```

选择结果：**默认仍是 v3**。

- 017 开发集 0–600 秒：v3 为 P 88.9% / R 88.9%，v4 为 P 84.2% / R 88.9%。
- 017 留出集 600–1200 秒（当时标签未冻结）：v3 为 P 78.9% / R 71.4%，v4 为 P 88.9% / R 76.2%。
- 017 门控 v3 的整课事件级重放：v4 为 P 78.1% / R 73.5%，低于 v3，未采用。
- 结论与作废条件见 D-012；v4 仅通过 `SEEWO_LLM_PROMPT_VERSION=nlp-intent-v4` 显式启用。

## 8. 源文件

- `classroom_intent/nlp.py`：Prompt 常量、模型调用、解析、缓存、二遍召回。
- `classroom_intent/rules.py`：门控与短残句过滤。
- `classroom_intent/postfilter.py`：教师话语、任务说明、短确认、齐说与内容核对过滤。
- `classroom_intent/addressing.py`：点名、群体指令与站立类型规范。
- `classroom_intent/boundaries.py`：新问句、接力与事件起点。
- `classroom_intent/fsm.py`：事件合并、闭合、撤回与状态机。
- `DECISIONS.md`：D-004 至 D-025。
