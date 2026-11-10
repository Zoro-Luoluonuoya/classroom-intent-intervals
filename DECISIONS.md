# DECISIONS —— 拍板即冻结

> 用途：只收**已经拍板、不许再议**的结论。会话开头与 `CLAUDE.md` 同级加载，AI 每次开工先读它。
> 为什么需要它：某项目把语音方案定稿只写在 spec 里，4 天后还在静默用旧方案——用户问"我们不是说好了吗"。
> 三条纪律：①只收定稿结论，不收讨论过程与未定项；②每条必须有作废条件；③改一条 = 改结论 + 写日期 + 说明谁拍的板。
>
> **这个文件宁可空着，也不要填假决策。** 空着只说明项目刚起步；填假的会让 AI 按错误前提干活。

---

## D-001 Spec v0.1 作为执行准则（2026-11-09 用户拍板）

- **结论**：项目开发、数据契约、验收判断和范围变更以 `docs/spec.md` v0.1 为唯一执行基线；未写入该文件的需求不顺手扩展，变更先改 spec 再改代码。
- **适用范围**：`docs/spec.md`、后续源码、测试、验收报告和交付说明。
- **作废条件**：导师评审或实测数据证明核心任务口径不可行，或用户明确指定新版本 spec 取代本版本。
- **依据**：用户原话“上面那份方案就作为我们将要执行的方案准则”。

---

## D-002 全量处理 17 节课程（2026-11-09 用户拍板）

- **结论**：S3 批量处理 `data/raw/` 中全部 17 节课程音频，不再只处理需求原文中的 10 节。
- **适用范围**：课程批处理清单、运行报告、验收统计和数据完整性说明。
- **作废条件**：用户明确指定只处理其中部分课程，或后续补充/删除课程音频后重新确认范围。
- **依据**：用户原话“1.全部处理”；`data/raw/audio_index.csv` 当前登记 17 节，总时长约 11 小时 16 分。

---

## D-003 音频格式：AAC 直推探测优先，转码兜底（2026-11-09 拍板；2026-11-10 用户确认修订）

- **结论**：`data/raw/` 中 16 kHz 单声道 AAC/MP4 只读。S2 先用 10–30 秒真实课堂音频探测平台是否支持原容器直推（`voice_format` 取 AAC/M4A 的平台枚举写法）；可用则 `aac_direct` 直推，省去解码和一次有损转换。不可用或枚举未透出时，回退 `transcode`：解码为 16 kHz、单声道、16-bit little-endian PCM，再按 ASR 实际支持格式编码。两条路径都实现，由 `SEEWO_ASR_SEND_MODE` 切换；未确认的容器或编码不得送入 ASR。
- **适用范围**：音频解码、ASR adapter、缓存片段、实时回放、格式配置和 S2 联调顺序。
- **作废条件**：平台实测确认完全不支持 AAC/M4A 直推（则直推分支作废，转码分支继续有效）；或用户明确要求固定单一格式并放弃双路径。
- **依据**：腾讯云实时语音识别文档（2026-11-03 更新）列出的支持格式含 `aac`/`m4a`，要求 16 kHz/8 kHz、16 bit、单声道，与源音频参数一致；平台侧 `AsrVoiceFormatType` 字符串写法仍待一次联调确认。用户 2026-11-10 确认“那你改一下”。

---

## D-004 研究口径：完整区间、多类型、总体达标（2026-11-10 用户确认）

- **结论**：
  1. **Q3 完整区间**：主互动区间从最早可判定教师意图的稳定片段开始，延伸到学生应答结束；教师语句结束只代表意图成立，不是区间终点。证据区间继续单独保留，用于解释判定依据。
  2. **Q6 多类型**：同一句复合指令（如“请起立并举手回答”）允许同时命中多个互动类型；同一条事件携带 `intent_types` 列表，只输出一条区间，不拆成重复事件。
  3. **Q7 总体达标**：验收以总体微平均 Precision/Recall 达标为准，同时必须报告三类各自的 TP/FP/FN 与 P/R；某一类与总体相差 ≥10 个百分点或正例少于 5 条时，必须单列原因分析。
- **适用范围**：事件数据契约、状态机合并与收口、标注口径、P/R 统计和验收报告。
- **作废条件**：导师或验收方明确改回单标签、教师语句结束即收口，或改为三类分别达标；变更需重标受影响样本并升 spec 版本。
- **依据**：用户 2026-11-10 原话“1.完整区间 2.允许多事件 3.总体达标，如公差较大需分析原因”，对应 spec Q3、Q6、Q7。

---

## D-005 ticket 鉴权以开放平台 SDK 源码为准（2026-11-10 用户提供 SDK 源码）

- **结论**：ASR 握手 ticket 由 `POST {authHost}/api/v1/ticket/access` 获取，空 body；`sign = md5("appId={appId}&appSecret={appSecret}&timestamp={毫秒}")`，小写 16 进制；请求头 `x-open-sign`、`x-open-timestamp`、`x-open-appId`、`x-open-userId`；成功判定 `code == "200"`（字符串），ticket 取 `body.ticket`。`scripts/get_ticket.py` 默认走 native 实现；仅当 `SEEWO_TICKET_API_URL` 非空时走 generic 兜底。
- **适用范围**：`scripts/get_ticket.py`、ASR adapter 建连前取票、`.env` 中 `SEEWO_AUTH_HOST` / `SEEWO_TICKET_API_PATH` / `SEEWO_TICKET_RESPONSE_FIELD` 三项配置。
- **作废条件**：平台改用 OAuth/accessToken 换 ticket；或官方文档给出的签名规则与 SDK 源码不一致，且以文档为准时。
- **依据**：`seewo-ai-open-sdk` 的 `auth/AiOpenAuthApi.getTicket()` 与 `constants/AiOpenApiConstants`；SWQA 接口页 `api/14277/interface/76849`（ticket 有效期 5s、用户级、每次重新生成、请求 timestamp 5 分钟内有效）。

---

## D-006 音频格式走已验证的 PCM 路径（2026-11-10 实机验证后拍板）

- **结论**：`voice_format` 取字符串 `PCM`，传输 16 kHz、单声道、16-bit little-endian 裸 PCM；`SEEWO_ASR_SEND_MODE=transcode` 作为默认路径。D-003 中「AAC 直推优先」降级为**未验证的优化项**——想省解码可以试，但不作为默认，也不占用工期。
- **适用范围**：ASR adapter 的音频编码、`.env` 的 `SEEWO_ASR_SEND_MODE` / `SEEWO_ASR_VOICE_FORMAT`、S3 批处理的解码环节。
- **作废条件**：实测 AAC 直推可用，且识别质量与首结果延迟不劣于 PCM 路径，可改回直推优先。
- **依据**：2026-11-10 11:40 实机联调，`wss://ai-open.test.seewo.com/websocket/v1/asr` + `engine_model_type=COMMON_CHINESE_16K` + `model_type=TENCENT_SPEECH_RECOGNITION` + `voice_format=PCM`，14 秒真实课堂音频返回 27 帧、`code` 全 0、`finalFlag=1`、转录文本正确。详见 `docs/阻塞清单-ASR接入.md` 第八节。

---

## D-009 ASR 采用“候选→终稿”双轨，候选事件可被终稿撤回（2026-11-10 用户接受建议）

- **结论**：`sliceType=1` 作为开放候选，同一 `(voiceId,index)` 的 `sliceType=2` 作为终稿；候选与终稿共享 `segment_id`，按“同 ID 追加修订”覆盖证据，不新建重复事件。候选先输出 `open` 事件以满足首结果时延；终稿若不再命中目标意图，则从最终事件流撤回该候选，只在 `event_revisions.jsonl` 留下 `retracted` 审计记录。纯证据延长不重复推送 `event_update`，只落库，收口时输出最终区间。
- **适用范围**：`classroom_intent/asr.py` 的片段产出、`pipeline.py` 的修订处理、`fsm.py` 的事件覆盖/撤回、`store.py` 的证据 UPSERT、`probe.py` 的成功判定（仍只认终稿）、`.env` 的 `SEEWO_ASR_EMIT_PARTIALS` / `SEEWO_ASR_PARTIAL_INTERVAL_MS` / `SEEWO_ASR_PARTIAL_MIN_CHARS`。
- **作废条件**：服务端开始提供可靠的词级 `stableFlag` 或改变 `sliceType` 语义；或实测表明只靠终稿也能稳定满足 P95≤30 秒。
- **依据**：2026-11-10 抓取 49 帧真实响应，同一句话 `voiceId/index` 不变，`sliceType=1` 文本单调增长、`endTime` 递增，`sliceType=2` 为终稿；30 秒样本首候选在音频 1.74 秒出现，终稿在 30 秒出现；20 秒端到端运行首事件输出于音频 6.54 秒。

---

## D-007 意图分析改用平台 NLP 接口，不引入外部 API key（2026-11-10 实测后拍板）

- **结论**：意图分析走希沃 AI 开放平台的 `POST https://ai-open.test.seewo.com/api/v1/nlp/chat/completion`，鉴权用 `appId` + `accessToken`（由 appId+appSecret 换取，2 小时有效）。首轮模型 `OPENAI_GPT_35`，升级模型 `OPENAI_GPT_4`。**不再向项目方索要外部 LLM 的 endpoint/model/key**，spec 的 Q2 按"平台内接口"落地。
- **适用范围**：意图分析 adapter、`.env` 的 `SEEWO_LLM_BASE_URL` / `SEEWO_LLM_MODEL` / `SEEWO_LLM_FALLBACK_MODEL`、成本统计与模型分层策略。
- **作废条件**：平台侧回收该应用的 NLP 权限，或实测质量不满足验收（P/R 不达标）且平台无更强模型可用。
- **依据**：2026-11-10 实测，`OPENAI_GPT_35` 返回 5.4s、`OPENAI_GPT_4` 返回 6.8s，两者 `code=0` 且能输出期望 JSON；`OPENAI_GPT_4O` / `DEEPSEEK_CHAT` / `QWEN_TURBO` 等返回 `code=4000`（该账号未开通）。

---

## D-008 userId 用项目固定标识，不再等待真实 UID（2026-11-10）

- **结论**：`SEEWO_USER_ID` 取固定标识 `classroom-intent`，不再为此阻塞开发。ticket 接口与 NLP 接口**均不校验该值**（已实测：`probe-uid` 同样可出票、可调 LLM），因此它在本项目中的作用仅是"归属标签"，不参与鉴权。
- **适用范围**：`.env` 的 `SEEWO_USER_ID`、ticket 取票、LLM 调用的 `x-open-userId` / `user` 字段。
- **替换条件**：以下任一情况出现时，必须换成真实希沃 UID——① 平台开始按 userId 维度校验或授权；② 需要按用户维度统计用量或排查限流；③ 平台明确要求 uid 合法。替换方式只需改 `.env` 一行。
- **依据**：2026-11-10 实测。查询真实 UID 的路径已穷举：网关不提供用户查询接口（`/user/info`、`/user/me`、`/user/current`、`/app/info`、`/developer/info` 全为 404）；控制台 `open.seewo.com/dashboard` 需登录，非本人账号无法获取。单账号单项目场景下，用量按 appId 归集已足够。

---

## D-010 平台 NLP 走规则门控、窗口化、锁存与缓存（2026-11-10 用户要求）

- **结论**：单句模型调用实测 5–7 秒，禁止逐 ASR 片段调用。意图分析固定为：①规则先筛，非候选不调用模型；②每次带最近 20 秒上下文；③同一片段一旦得到正向结论就锁存，后续候选直接复用，负结论至少间隔 4 秒再重试；④`sliceType=2` 终稿必调一次；⑤结果按“模型 + Prompt 版本 + 窗口文本”写入 SQLite 缓存；⑥`OPENAI_GPT_35` 失败时回退 `OPENAI_GPT_4`，模型整体失败再回退规则结论并记 `degraded`；⑦accessToken 进程内缓存 2 小时，提前 5 分钟刷新。
- **适用范围**：`classroom_intent/nlp.py`、`scripts/run_course.py` 的 `--analyzer nlp`、`.env` 的 `SEEWO_LLM_*`、manifest 的 `analyzer_stats`。
- **作废条件**：平台提供低延迟批量接口；或冻结标注集证明规则门控漏报导致 Recall <85%，需改成更宽的门控。
- **依据**：2026-11-10 真实 30 秒课堂音频，逐片段策略调用 10 次、总模型耗时 17 秒；改为规则门控+锁存后降到 2 次，事件正常输出，首结果延迟 2.49 秒；相同素材二次运行命中 2 次磁盘缓存。

---

## D-011 模型门控升到 v3，Prompt 升到 v3（2026-11-10 用户批准执行）

- **结论**：默认门控改为“任意疑问词即调用模型”，默认 Prompt 改为 `nlp-intent-v3`。规则 `analyze_text()` 仍是高精度降级路径；门控只决定是否问模型，不直接产出事件。课堂事务（纪律、设备、上厕所、上下课问候、拿物品、调座位）继续在子句级排除。
- **适用范围**：`classroom_intent/rules.py` 的 `should_consult_model()`、`classroom_intent/nlp.py` 的 `gate_version` / `SYSTEM_PROMPT`、`.env` 的 `SEEWO_LLM_GATE_VERSION` 与 `SEEWO_LLM_PROMPT_VERSION`、`scripts/replay_segments.py`。
- **作废条件**：冻结人工标注集显示 Precision <90% 或 Recall <85%；或全量课程出现模型调用量/延迟不可接受。此时优先回退到 v2 门控，或收紧“自问自答/齐说/残句”规则。
- **依据**：课程 017 的 152 个稳定片段离线回放（不重跑 ASR）。v1 门控 2 个事件；v2 门控 + prompt v2 9 个事件；v2 门控 + prompt v3 22 个事件；v3 门控 + prompt v3 25 个事件、75 次调用、模型总耗时 98.2 秒、最大单次 4.66 秒。详表见 `docs/S4-门控对比-017.md`。Precision 尚未由人工标注确认。

---

## D-012 默认保留 prompt v3，prompt v4 仅作实验（2026-11-10）

- **结论**：门控保留“任意疑问词 + 少于 4 个汉字的残句过滤”；Prompt 默认继续用 `nlp-intent-v3`。`nlp-intent-v4` 只通过 `SEEWO_LLM_PROMPT_VERSION` 显式启用，不作为默认。
- **适用范围**：`classroom_intent/nlp.py` 的 `PROMPT_BY_VERSION`、`classroom_intent/rules.py` 的短残句过滤、`scripts/replay_segments.py --prompt`。
- **作废条件**：留出集 `600–1200 s` 冻结后，v4 的 Precision 和 Recall 同时优于 v3，且没有新的类型误判；或人工标注证明 v3 的系统性漏报无法通过其它方式修复。
- **依据**：开发集 `0–600 s` 上 v3 为 P=88.9%/R=88.9%，v4 为 P=84.2%/R=88.9%；v4 修好 `#8/#16` 但新增 `#20` 误报并漏掉 `476.8 s`，还在 `867.5 s` 幻觉出 `invite_hand_raise`。留出集提案指标 v3 为 P=78.9%/R=71.4%、v4 为 P=88.9%/R=76.2%，但留出集标签尚未冻结，不能作为最终结论。详见 `docs/S4-门控对比-017.md`。

---

## D-013 仪式性提问不计入目标事件（2026-11-10 用户拍板）

- **结论**：没有点名、没有明确作答对象、紧跟教师讲解并迅速过渡的反问，按“仪式性提问/教学确认”排除，不输出事件。典型例子是“能口算出来了吗？可以了吧？”。如果同一句前有点名、明确邀请或可观察的等待回应，仍按作答邀请处理。
- **适用范围**：人工标注口径、Prompt 判定、规则门控与后续评估。
- **作废条件**：用户修改标注口径，或冻结样本证明该口径导致 Recall 低于 85% 且无法通过其它方式补回。
- **依据**：课程 017 留出集 `1194.9 s` 经用户复核判为仪式性提问；该片段没有作答对象，连续两个反问后直接过渡。详见 `docs/S4-留出集-017-600-1200s.md`。

---

## D-014 启用短仪式/齐说过滤与二遍召回（2026-11-10 用户批准执行）

- **结论**：在 prompt v3 之后增加两层后处理：①30 字以内、整段为齐说或仪式性反问的片段直接排除；②门控命中、首判为空、稳定终稿的片段，用聚焦 Prompt 做一次二遍召回。默认启用，可用 `SEEWO_LLM_REFINE=0` 关闭。
- **适用范围**：`classroom_intent/nlp.py` 的 `is_non_target_short` / `_refine`、`.env` 的 `SEEWO_LLM_REFINE`、`scripts/replay_segments.py --refine`。
- **作废条件**：事件级评估显示 Precision <90% 或 Recall <85%；或二遍召回使首结果 P95 超过 30 秒；或全量 17 课出现无法接受的模型成本。
- **依据**：课程 017 两个冻结片段集，片段级合并指标 TP=33、FP=3、FN=5，P=91.7%、R=86.8%；开发集 88.9%/88.9%，留出集 94.4%/85.0%。二遍召回在 34 分钟课程上触发 24 次、命中 5 次、额外耗时 43.5 秒、最大单次 3.7 秒。详见 `docs/S4-门控对比-017.md`。

---

## 什么才算"拍板了"

| 算 | 不算 |
|---|---|
| 用户明确说了"就这么定""以后都这样" | AI 自己判断"应该这样"，用户没表态 |
| 有具体做法，能判断对错 | "要保证质量""注意性能"这类没法判断的 |
| 附了依据（spec / 数据 / 实测） | "业界都这么做"但没查证 |

## 什么不该写进来

- 还在讨论的方案 → 放 spec 的「待澄清问题」
- 一次性的临时处理 → 在当次回复里说清「仅本次」
- 能从代码直接读出来的事实 → 属于架构文档，不属于决策（决策记的是"为什么"，不是"是什么"）

## 新条目模板（复制这段）

```markdown
## D-00X <决策名>（YYYY-MM-DD 谁拍的板）

- **结论**：
- **适用范围**：
- **作废条件**：
- **依据**：
```

## 一条填好的示例（看懂格式即可，不要抄内容）

```markdown
## D-001 外部 API 超时统一 10 秒、不自动重试（2026-01-01 用户拍板）

- **结论**：所有外部 API 调用超时固定 10 秒，失败直接报错，不做静默重试。
- **适用范围**：`src/api/` 下所有请求。
- **作废条件**：出现"10 秒不够用、且用户明确要求重试"的场景；或误码率高于 5% 需要重试兜底。
- **依据**：spec 第 3 节；实测 95 分位响应 2.3 秒；用户原话"宁可报错也别等"。
```
