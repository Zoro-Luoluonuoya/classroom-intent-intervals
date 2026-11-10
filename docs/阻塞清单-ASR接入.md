# ASR 接入阻塞清单

> 2026-11-09 汇总，二轮更新（腾讯官方文档到货后），三轮更新（`seewo-ai-open-sdk` 源码 + SWQA 接口页到货后）。
> 合并两个开发侧（Codex / WorkBuddy）的问题，去重后按「**谁能解决**」分类。
> 用法：S2 开工前逐条清零。有答案就改成「已确认」并写依据（文档哪一节 / 谁说的 / 哪次实测），不要删条目。

## 当前结论

**S2 已实测打通，不再有硬阻塞。** 2026-11-10 11:40 实机验证：取票 → WebSocket 握手 → 推送 PCM → 收到真实转录文本，全链路成功。

| 事项 | 状态 |
| --- | --- |
| appId / appSecret | ✅ 有效（accessToken 与 ticket 均返回 `code=200`） |
| ticket 鉴权与签名 | ✅ 源码还原 + 实机通过 |
| WS 握手（地址、参数命名） | ✅ 101 成功，`ai-open.test.seewo.com` + snake_case 参数 |
| `voice_format` | ✅ `PCM` 大写字符串，配 16k/单声道/s16le |
| `model_type` | ✅ 已确认账号可用 `TENCENT_SPEECH_RECOGNITION` |
| userId | ⚠️ 临时用 `probe-uid`，握手不校验；仍需换真实希沃 UID |
| 并发配额 | ❌ 未测（只影响跑批时长，不阻塞联调） |

**唯一遗留的小问题**：`wordList` 默认为空（27 帧零词），词级 `stableFlag` 需要服务商参数开启；`sliceType=2` 稳态帧一句话只出现一次的问题已用 D-009 双轨解决。真实 userId 与并发配额仍待确认。

---

## 一、硬阻塞（已解除）

### B-01 ticket 鉴权接口的完整定义 · 状态：✅ 已解决（源码级）

依据：`seewo-ai-open-sdk` → `src/main/java/com/seewo/ai/open/sdk/auth/AiOpenAuthApi.java` 的 `getTicket()`，配合 `constants/AiOpenApiConstants.java`，再用 SWQA 接口页交叉验证。

| 项 | 内容 |
| --- | --- |
| 方法 | `POST` |
| 路径 | `/api/v1/ticket/access`（常量 `API_AUTH_TICKET`） |
| 地址 | `authHost` + 路径。生产 `https://openapi.seewo.com`，测试 `https://openapi-beta.test.seewo.com` |
| 请求体 | 空 body（SDK 传 `RequestBody.create("", MediaType.parse("application/json"))`） |
| 签名串 | `appId={appId}&appSecret={appSecret}&timestamp={毫秒时间戳}` |
| 签名算法 | 对该字符串取 **MD5，小写 16 进制**（`md5Encode(sb, "utf-8", false)`，`uppercase=false`） |
| 请求头 | `x-open-sign`=签名串结果、`x-open-timestamp`=同一毫秒时间戳、`x-open-appId`、`x-open-userId` |
| 成功判定 | 返回体 `code == "200"`（字符串比较，不是数字 200） |
| ticket 位置 | `body.ticket` |
| 其它返回字段 | `body.expireTime`（缓存时间，秒）、`body.expireAt`（何时过期）、`body.createTimestamp`、`subCode`、`message`、`subMessage` |
| SWQA 补充语义 | ticket 有效期 5s、**用户级**、每次调用重新生成、旧 ticket 不受影响；**请求 timestamp 5 分钟内有效** |
| 实现状态 | `scripts/get_ticket.py` 的 native 模式已实现；`--check` 校验必填项、`--show-request` 脱敏打印、失败码 3/4 区分 HTTP 与解析 |

**由此产生的两个纠正**：

1. `appSecret` 是**必需项**，不是"有就一起给"。签名串里没有它算不出 sign。
2. 不存在"测试环境专属 appId"这种说法。SDK README 明确写「只需在生产环境申请应用，并在配置中固定生产环境的 auth.host」；host（业务域名）才分 dev/fat/pro。所以凭据按生产发，联调可以先指 dev 域名。

---

## 二、账号与凭据状态

| 编号 | 事项 | 状态 |
| --- | --- | --- |
| B-02 | `app_id` + `user_id` | ✅ 已闭环（appId 有效；userId 按 D-008 用固定标识 `classroom-intent`，ticket 与 NLP 均不校验） |
| B-03 | `appSecret` | ✅ 已提供（native 签名实机通过） |
| B-04 | 凭据属测试还是正式环境 | ✅ 结论明确：**按生产环境申请**（SDK README 原文），auth.host 固定 `https://openapi.seewo.com`；业务 host 可指 dev 联调 |
| B-04b | 测试环境该用 `ai-open-dev.test` 还是 `ai-open.test` | ✅ 已实测：`ai-open.test.seewo.com` 可正常握手与识别；`-dev` 主机名曾返回 HTTP 404，当前配置统一用 `ai-open.test` |

**现在只需要问两件事**：

> 这组凭据对应的真实 userId 是多少？该 appId 的 ASR 并发配额是多少？

---

## 三、服务商文档已回答的（二轮新增）

依据：`https://cloud.tencent.com/document/product/1093/48982`（腾讯云实时语音识别 WebSocket，最近更新 2026-11-03）。

### B-08 时间戳单位 · 状态：✅ 已确认（毫秒）

官方示例里一句"实时语音识别"对应 `start_time: 0, end_time: 2840`，词级 `{"word":"我","start_time":380,"end_time":680}`。2.8 秒的话 → **单位是毫秒**。

这条直接决定意图区间精度，之前的"待实测"可以销掉。

### B-07 中间结果与片段语义 · 状态：✅ 已确认

`slice_type` 就是稳态/非稳态的判定位（平台 DTO 里那个没解释的 `sliceType` 字段，就是这个）：

| slice_type | 含义 |
| --- | --- |
| 0 | 一段话开始识别（需 `filter_empty_result=0` 才回调） |
| 1 | 一段话识别中，`voice_text_str` 为**非稳态**，可能多次返回、内容会变 |
| 2 | 一段话识别结束，为**稳态**，不再变化 |

可能出现序列：`0-1-2`（有中间结果多次 1）、`0-2`、`2`（直接给完整结果）。

**对课题的直接意义**：意图区间必须**只认 `slice_type=2`（稳态）+ `final flag`**，拿 slice_type=1 的结果去切区间会造成重复和抖动。这是 S2 解析层的硬规则。

同时确认发送节奏：建议每 200ms 发 200ms 音频（1:1 实时率），16k 采样对应 PCM 每包 6400 字节；包间隔超过 6 秒会报错断连。

### B-05 音频格式 · 状态：✅ 已解决（实机验证：`voice_format=PCM`）

腾讯侧已明确：

- 音频格式：`pcm、wav、opus、speex、silk、mp3、m4a、aac`
- 音频属性：采样率 16000Hz 或 8000Hz、16bits、**单声道**
- 原生 `voice_format` 是整数枚举：1=pcm、4=speex、6=silk、8=mp3、10=opus、12=wav、14=m4a、16=aac

**实机结论（2026-11-10）**：平台侧枚举用**字符串 `PCM`**，配 16 kHz/单声道/s16le 裸 PCM 推流，8 秒音频返回 15 帧文本、`code` 全为 0、`finalFlag=1`。**这是本项目第一次真实跑通 ASR 识别。**

因此 D-003 的排序改为：**转码 → PCM 是已验证的默认路径**；直推 AAC 降为未验证的优化项（想省解码再试，不试也不影响进度）。

### B-05b `AsrVoiceFormatType` 枚举写法 · 状态：✅ 已解决

`PCM`（大写字符串）实测可用。其余取值未逐一验证，也没有必要——转码路径已经能稳定工作。

### B-09 并发与连接限制 · 状态：⚠️ 部分解决（腾讯侧已知，平台侧未知）

- 单账号默认并发 **200 路**（腾讯侧，可购买提升）
- 客户端 **15 秒**不发数据 → 4008 断连；包间隔超 6 秒 → 报错
- 发送速率超 1:1 → 4000 错误，且明确"**1 秒内最多发送 3 秒音频数据**"（即最快 3 倍速）
- 单句话最长 60 秒（`max_speak_time` 默认 60000，超时强制断句）

**这条带出一个项目级风险，见下节。**

---

## 四、仍未解决（需账号或实测）

| 编号 | 事项 | 状态 | 怎么定 |
| --- | --- | --- | --- |
| B-06 | 用哪家模型（TENCENT / TING_WU / GOOGLE） | ⚠️ 建议 TENCENT，待确认开通情况 | 见下方推荐理由 |
| B-10 | 意图模型 endpoint / model / 密钥 | ✅ 已解决（2026-11-10 实测）：同一 appId 已开通平台 NLP，`POST https://ai-open.test.seewo.com/api/v1/nlp/chat/completion`，`OPENAI_GPT_35` / `OPENAI_GPT_4` 均可用，**不需要另找 API key** |
| B-05b | 平台侧 `AsrVoiceFormatType` 字符串写法 | ❌ 未解决 | 拿到账号后试一次 |

### B-06 为什么建议选腾讯

不是偏好问题，是**证据充分度**问题：腾讯这篇文档把区间识别需要的三样东西全给了 —— `slice_type`（稳态判定）、词级 `start_time/end_time`（毫秒）、`stable_flag`（逐词稳定标识）。阿里听悟和 Google 的文档尚未核对，若要用需要同样验证这三点。**先按 TENCENT 落地**，其余两家作为备选。

---

## 五、二轮暴露的新风险：吞吐假设错了

这是本次最该记下来的一条，因为它影响课题进度而不只是一行代码。

- 音频总量：17 节 ≈ **11 小时 16 分**
- 发送速率：官方建议 1:1 实时率；**上限 3 倍速**（1 秒内最多发 3 秒音频）
- 推算：串行按 1:1 → **11 小时+**；按上限 3 倍速 → **约 3.8 小时**；再扣并发

结论：**S3 全量处理不可能靠"本地跑一遍"完成**，必须并行（200 并发够，但平台配额未知），或者接受 4~11 小时的机器等待。这需要在写 S3 批处理之前就定下来，否则会在最后一天发现跑不完。

---

## 六、S2 联调参数清单：请求 snake_case、响应 camelCase（别再猜）

来源：`docs/需求原始材料/ASR接口摘要-2025-05-26.md`（inner-cloud 1541 抓取）。这一节是为了终止「参数名要等联调才知道」的猜测——文档里写得很明确。

### 6.1 握手用 URL query，**全部 snake_case**

| 参数 | 必传 | 值 | 备注 |
| --- | --- | --- | --- |
| `app_id` | 是 | 开放平台 appId | 不是 `appId` |
| `user_id` | 是 | 用户 UID | 不是 `userId` |
| `ticket` | 是 | `get_ticket.py` 取回的一次性票 | 5 秒有效期 |
| `engine_model_type` | 建议 | 默认 `COMMON_CHINESE_16K` | 平台封装名，非腾讯原生 `16k_zh` |
| `voice_format` | 建议 | 文档默认 `SPEEX` | 取值未列全，见 6.3 |
| `model_type` | 建议 | `TENCENT_SPEECH_RECOGNITION` / `TING_WU_SPEECH_RECOGNITION` / `GOOGLE_SPEECH_RECOGNITION` | 这三个就是全部合法值 |
| `sample_rate` | 建议 | 16000 | 与源音频一致 |

**结论**：`build_ws_url` 若按 camelCase（`appId=..&userId=..&engineModelType=..`）拼，握手会失败。**这条不需要等联调，现在就该改成 snake_case。**

### 6.2 响应 JSON 是 **camelCase**，与请求参数不是同一套命名

| 字段 | 含义 |
| --- | --- |
| `code` | 0 为成功 |
| `errorMsg` | 成功为 `success` |
| `data.voiceText` | 当前一段话文本 |
| `data.voiceId` | 本次 WS 请求唯一标识 |
| `data.index` | 段落在音频流中的序号，从 0 递增 |
| `data.startTime` / `data.endTime` | 该段起止时间 |
| `data.finalFlag` | =1 表示整条音频流识别结束 |
| `data.wordList` | 词列表：`word`、`startTime`、`endTime`、`stableFlag` |
| `data.sliceType` | 段状态；对应腾讯 `slice_type`，**只认稳态（=2）切区间** |

两条硬规则：
1. **请求 snake_case、响应 camelCase**，解析层别复用同一份字段名映射；
2. `stableFlag=1` 是词级稳定、`sliceType=2` 是段级稳态，两者不等价，切区间用后者。

### 6.3 `voice_format` 枚举：不必先填，可一次探测

文档对 `voice_format` 只写「默认 SPEEX」，没列全取值。三种处理，按成本排序：

1. **先不传**：该参数是「建议」级，服务端按默认 `SPEEX` 走。能出结果就说明链路通，格式问题留到质量对比阶段再优化；
2. **要直推 AAC**，在同一个连接上依次试三个候选：`AAC`、`aac`、`16`（腾讯侧整数枚举 16=aac）。握手被拒就是写法不对，换成下一个，最多 3 次；
3. 若三个都不通，回退 `transcode`（D-003 已定两条路径并存），把 16 kHz/单声道/s16le PCM 编码后发送。

**判定信号**：握手成功且首个 `sliceType=2` 片段的 `voiceText` 非空 = 格式被接受；握手即断或 `errorMsg` 非 `success` = 格式不被接受。不要用「连接建立了」当成功标准，要看到稳定文本。

### 6.4 官方文档原文核对（2026-11-10，接口页 1541 全文）

对方补齐了文档全文，逐条比对结果：

| 项 | 官方原文 | 结论 |
| --- | --- | --- |
| 握手参数命名 | 表格列为 `app_id` / `user_id` / `ticket` / `engine_model_type` / `voice_format` / `model_type` / `sample_rate` | ✅ 与 6.1 一致，`build_ws_url` 改 snake_case 是对的 |
| `model_type` 取值 | 明确三个：`TING_WU_SPEECH_RECOGNITION` / `TENCENT_SPEECH_RECOGNITION` / `GOOGLE_SPEECH_RECOGNITION` | ✅ 取值集合确认，可用 |
| `voice_format` 取值 | 仍只写「默认为 SPEEX」+ 枚举类名 `AsrVoiceFormatType`，**没有列具体值** | ❌ 仍未知，按 6.3 探测或先不传 |
| `engine_model_type` 取值 | 默认 `COMMON_CHINESE_16K`，枚举类 `AsrEngineModelType` | ✅ 默认值可用 |
| WS 成功码 | **`code` 为 0 表示成功**，`errorMsg` 成功时为 `"success"` | ⚠️ 与 ticket 接口的 `code == "200"` **不同**，两处判定不能复用同一函数 |
| `sliceType` | 出现在返回示例 JSON 里，但参数表**没有解释它的含义** | ⚠️ 说明它是服务商透传字段；按腾讯 `slice_type`（0 起始 / 1 非稳态 / 2 稳态）处理，联调时验证 |
| 握手扩展性 | 原文：「**支持服务商特性，按照服务商的参数名称直接拼接在 url 后面即可**」 | ✅ 新能力：可直接透传腾讯原生参数（VAD、最长句、词级返回等），无需平台改代码 |
| 并发 / 限流 | 全文没有 | ❌ 仍需问账号管理员 |

**由此产生的三条硬提醒**：

1. **两个成功码不同**：ticket 判 `"200"`（字符串），WS 响应判 `0`（数字）。写成同一个 `is_success()` 会埋雷。
2. **`wordList` 不一定有内容**：词级返回通常由服务商参数控制（腾讯侧需要显式开启），不要假设 `wordList` 默认非空。区间精度若依赖 `stableFlag`，联调第一件事就是确认词级是否已开、怎么开。
3. **可透传服务商参数是双刃剑**：能拿到 VAD、最长句等更好控制，但一旦传了平台不认的参数，可能直接握手失败——所以透传参数要按「先最小集跑通，再逐个加」的顺序验证，不要一次拼一堆。

---

## 七、已经确认的事实（不要再重复问）

- **WebSocket 地址**：内网测试 `wss://ai-open.test.seewo.com/websocket/v1/asr`（早期记的 `-dev` 域名同 IP，也能通）；线上正式 `wss://ai-open.seewo.com/websocket/v1/asr`；海外 `wss://ai-open.r302.cc/...`。依据 2026-11-10 官方「请求和鉴权地址」表，**鉴权地址内网与线上统一为 `https://openapi.seewo.com`**
- **是流式的**：握手成功后持续推二进制流，无额外分片协议
- **结束包**：文本帧 `{"type": "end"}`
- **`engine_model_type`** 默认 `COMMON_CHINESE_16K`（平台封装名，非腾讯原生 `16k_zh`）
- **原始音频实测**：1 声道 / 16000 Hz / AAC / 34 kbps，单节 36 分钟
- **`ticket` 有效期 5 秒**，每次建连前重新取，不可缓存
- **有中间结果**：`slice_type=1` 是非稳态，必须过滤掉

---

## 八、实机联调记录（2026-11-10 11:40，首次真实跑通）

环境：`wss://ai-open.test.seewo.com/websocket/v1/asr`，`engine_model_type=COMMON_CHINESE_16K`，`model_type=TENCENT_SPEECH_RECOGNITION`，`sample_rate=16000`，`voice_format=PCM`，源音频取自 `data/raw/001_0aa4115f.mp4` 前 14 秒（afconvert 转 16k/单声道/s16le），200 ms 分包、1:1 推送。

| 轮次 | 输入 | 结果 |
| --- | --- | --- |
| 1 | 8 秒，不推音频只握手 + 发 end | 握手 101，返回 `{"code":0,"finalFlag":0,...,"errorMsg":"success"}` |
| 2 | 8 秒 PCM | 15 帧文本，`code` 全 0，`finalFlag=1`，文本如「蛋糕」「蛋糕好，谁会读这个词」 |
| 3 | 14 秒 PCM | 27 帧，`sliceType` 分布 `{1:23, 0:1, 2:1}`，`wordList` **全为空** |

识别的真实内容（第 3 轮末帧，`sliceType=2`）：

> 蛋糕好，谁会读这个词？先来读一读，认一认。青云蛋糕非常好，还有吗？你来，蛋糕非常棒，声音很响亮

**这条文本本身就是好消息**：句中「谁会读这个词」正是三类目标里的 `invite_answer_unspecified`，说明数据可用、场景对得上课题。

### 8.1 三条必须落到代码里的实测发现

1. **`sliceType=2` 一句话只出现一次，`=1` 会持续刷（本样本 23 次）**
   现在代码「只认 sliceType=2」的规则没错，但后果是：一句话要等它讲完才产出 1 个片段。教师若连续讲 40 秒，首个片段就要等 40 秒——**P95 ≤ 30 秒的验收线会因此被顶破**。需要在「早期输出」与「稳态确认」之间做双轨，见下。
2. **`wordList` 默认为空（27 帧零词）**
   词级 `stableFlag` 不会自动返回，需要服务商参数开启。区间精度若想靠词级边界，必须先解决这个；否则只能用「句级 startTime/endTime」。
3. **控制帧要单独处理**
   首帧和末帧的 `data` 里没有 `index`/`sliceType`（首帧只有 `voiceId`，末帧只有 `finalFlag=1`）。解析器不能假设每帧都有完整字段。

### 8.2 由此产生的设计选择（待拍板）

| 方案 | 做法 | 代价 |
| --- | --- | --- |
| A. 只认 2（现状） | 一句话讲完才出 1 段，语义最干净 | 长句会顶破 30 秒时延线 |
| B. 1 做早期、2 做确认 | 用最新 `sliceType=1` 文本做「开放事件」候选，`=2` 时定稿区间 | 需要去抖（同一 index 反复更新），事件可能被修订多次 |
| C. 按 5–15 秒强制切窗 | 不等句末，按窗口取最新文本判定 | 会切断跨句互动，且切点不自然 |

建议 B，与 spec 里「先 open、后 closed」的事件模型天然契合；这也是「首次输出延迟」和「最终区间质量」本来就需要分开度量的原因。

---

## 三问最终判定（三轮后）

| 原问题 | 判定 |
| --- | --- |
| 1. `AsrVoiceFormatType` 枚举、PCM 位深/声道/字节序 | ⚠️ **服务商侧明确，平台侧仍未**：腾讯侧格式集合、16bit、单声道、16k/8k 全明确且支持 aac；平台侧枚举字符串写法（B-05b）拿到凭据连一次即知。SDK 源码不含该枚举——它在另一个 artifact `com.seewo:seewo-ai-open-api:0.0.1-SNAPSHOT` 里，本次下载未包含 |
| 2. 用哪家模型、测试还是正式环境 | ✅ **环境问题闭环**：按生产申请、auth.host 固定 `openapi.seewo.com`。模型归属（腾讯/听悟/Google）仍属账号属性，看平台应用详情或试一次 |
| 3. 是否流式分片、单片时长、中间结果、结束包格式 | ✅ **全部有答案**：流式；200ms/包；有中间结果（`slice_type=1` 非稳态，需过滤）；结束包 `{"type":"end"}` |
| 4. ticket 从哪来（新增自问） | ✅ **源码级解决**：见 B-01。`scripts/get_ticket.py` 已实现 native 模式并测通 |

**一个新发现（可能改变 S2 路线）**：SDK 里除了 WebSocket ASR，还有一条 **SSE 通道** —— `SpeechRecognitionApi.stream()` 走 `POST {host}/api/v1/asr/recognition/stream`，只用 `accessToken` 鉴权（`accessToken` 有效期 2 小时，可缓存复用），不需要 ticket、不需要 WebSocket。

- 若这条通道对本账号开放，**S2 可以完全不依赖 ticket** 先跑通识别链路；
- 代价：SSE 是 HTTP 流式，不是真正的双向流，节流与重连语义和 WebSocket 不同，且是否支持同样的 `slice_type` 中间结果需要在 `seewo-ai-open-api` 的 DTO 里确认；
- 结论：**它是 plan B，不是 plan A。** 需求指定的是 WebSocket 那套，先按 B-01 已经打通的路径走；若凭据迟迟不到，用 SSE 做端到端链路验证，避免全项目被一个凭据卡死。

---

## 分工，避免重复实现

| 能力 | 归属 | 说明 |
| --- | --- | --- |
| ticket 获取 | ✅ 已完成（`scripts/get_ticket.py` native 模式） | adapter 通过 `SEEWO_TICKET_HELPER` 调用，**不要另写一套**；generic 模式保留作兜底 |
| 音频转码 | 已定（D-003） | 先直推 AAC，失败回退转码；两条路径都实现，由 `SEEWO_ASR_SEND_MODE` 切换 |
| WS 发送 / 重连 / 限速 | Codex（S2） | 必须遵守 200ms/包、6 秒间隔、3 倍速上限 |
| 响应解析 → 区间候选 | Codex（S2） | **只认 slice_type=2**，毫秒时间戳 |
| 吞吐与并行方案 | 已定（spec 5.6） | 默认并发 2，受平台配额限制；批处理前先探测并发安全值 |
| 意图模型接入 | 待定 | B-10 |

---

## 附一：可直接转发给对方的一段话（三轮更新版）

> 您好，ASR 接入的技术问题已经全部自查完毕，**现在只缺三个值与两个账号信息**，麻烦帮忙确认：
>
> 1. **appId、userId、appSecret 三个值**（appSecret 是签名必需项，缺了算不出 `x-open-sign`）。
> 2. 这组凭据是**生产环境**的吗？我这边 auth 地址按 `https://openapi.seewo.com` 配置，如果实际是测试环境请告诉我对应的 auth 域名。
> 3. 这个应用开通的是**哪家 ASR 模型**（腾讯 / 听悟 / Google）？
> 4. 该账号的 **ASR 并发配额**是多少路？我要在跑批前定并行度。
> 5. 顺带确认：`voice_format` 平台侧枚举的**字符串写法**（PCM / WAV / AAC 这种），拿到凭据我连一次就能试出来，但如果您手边有枚举表会更快。
>
> 已确认、不用再查的部分：WebSocket 地址（`wss://ai-open.seewo.com/websocket/v1/asr`）、流式发送、200ms 分包、1:1 实时率、3 倍速上限、结束包 `{"type":"end"}`、时间戳毫秒、`slice_type` 稳态语义、**ticket 接口 `POST /api/v1/ticket/access` 及签名规则（已按 SDK 源码实现并通过单测）**。
>
> 这些内容只放本机 `.env`（已 gitignore），不进仓库、不外发。


为什么要这么写：一次问完、每条都有明确交付物、把"我已经做完的"先摆出来，对方不需要重新理解上下文。

## 附二：自己先找的话，只找这四处

不需要通读文档，**只要 4 个字段**（URL、method、请求体字段、签名规则），按命中率排序：

| 顺序 | 位置 | 搜什么 |
| --- | --- | --- |
| 1 | 本地/共享盘的 demo 包、群文件、邮件附件 | `ai-open-demo`、`asr demo`、`seewo-ai-open`、`AiOpenAuthApi` |
| 2 | `inner-cloud.seewo.com` 的 AI 开放平台专区（不止 1541 这篇） | `getTicket`、`开放平台鉴权`、`ticket`、`ai-open` |
| 3 | `swqa.gz.cvte.cn` 接口页 api/14277 | 签下这台机器的登录态后，接口 76849 的请求参数页 |
| 4 | GitLab `sspc/pbs/bd/seewo-ai-platform` | `AiOpenAuthApi.java`、`auth` 包、`application.yml`（base url） |

命中任意一处就够，**不要整份文档丢过来**，把那段代码或那张参数表截下来即可（密钥打码）。

## 附三：什么必须外部给，什么我能自己做

| 事项 | 能不能自己做 | 原因 |
| --- | --- | --- |
| ticket 的签名算法与接口地址 | ✅ 已完成 | 从 `seewo-ai-open-sdk` 源码还原，`get_ticket.py` native 模式 + 6 项单测（含签名复算） |
| appId / user_id / appSecret | ❌ | 平台签发的凭据，编造无效 |
| Java demo → Python 移植 | ✅ 已完成 | 鉴权部分已等价实现，无需 demo |
| WS 协议实现（分包、限速、断连、解析） | ✅ | 协议已完全清楚，可用本地 mock WS 桩先跑通逻辑 |
| 时间戳换算、稳态过滤、区间合并 | ✅ | 毫秒单位 + `slice_type` 语义已确认 |
| 真实联调验证 | ❌ | 需要凭据齐全 |
