# DESIGN.md — 结题答辩 22 页

## ① 画布与安全区

- 画布 1280×720
- 顶条 y 0–64（全宽实色），内容区 y 84–620（高 536），页脚 y 670–694
- 内容左右边界 60 / 1220（内容宽 1160）
- 封面 / 结尾页不用顶条与页脚

## ② 配色（学术宝蓝，取自 academic scenario）

| 槽位 | Hex | 用途 |
| --- | --- | --- |
| 主色 | `#1E4FA8` | 顶条、编号块、强调、图表主序列 |
| 辅色 | `#3D7BD9` / `#E8EFF8` | 第二序列、结论条底、浅蓝卡底 |
| 强调色 | `#D9534F` | 仅 008 的 0 TP 与关键异常值，全篇 ≤3% |
| 数据黄 | `#FFC107` | 不使用（学术场景金色为 0） |
| 正文 | `#1A2230` / `#4A5568` / `#8B97A8` | 主 / 副 / 辅助 |
| 底色 | `#FFFFFF` | ≥60% |
| 分隔 | `#D6DCE5` | 1px 细线与卡片描边 |

纪律：蓝族合计 20–40%；白底 ≥60%；红 ≤3%；禁紫/粉/橙绿大色块。

## ③ 字体与字号

- 中文：思源黑体（Source Han Sans SC）；西文与数字：Arial
- 封面主标 56 / 英文副标 22 / 顶条主标 34 / 卡内小标 24 / 正文 19 / 表格 16 / 脚注 14 / KPI 巨数字 76
- 同页文字样式组合 ≤4 种；正文 ≥18px。

## ④ 视觉母题

- 顶部深蓝标题条（左主标题，右「章节号 · 英文名」）
- 标题条下第一块统一为**深蓝信息横幅**（kicker + 一句论断）
- 页脚左：课题名；右：`NN / 22`

## ⑤ 配图

不引入位图。全部用原生 Chart / SVG / Table / CodeBlock：本机无无头浏览器，HTML 复核页无法截图；技术答辩用真实终端输出比截图更可信。

---

## 逐页字段

| # | title | type | role | rhythm | layout | visual | visual_role | density | anti_pattern |
|---|---|---|---|---|---|---|---|---|---|
| 1 | 封面 | cover | hero | peak | 标题居中偏左 + 信息层 | 无 | — | 字约 40 | 禁止出现任何指标数字 |
| 2 | 结论先行 | content | hero | peak | KPI 三联数 + 判断条 + 四问路线 | L1 SVG 三联数字块 | anchor | 字约 150 | 禁止等宽卡片横排；禁止把 0% 缩成小字 |
| 3 | 需求如何变成可测口径 | content | supporting | valley | 三行四列对照表 | Table | evidence | 字约 220 | 禁止表格加行底色 |
| 4 | 难点：动作不等于意图 | content | supporting | valley | 2×2 反例矩阵 + 结论条 | 无（文字矩阵） | — | 字约 200 | 禁止用图标代替反例原文 |
| 5 | 系统全貌 | content | supporting | valley | SVG 五段链路 + 三约束 | L1 SVG 链路图（占 60%） | anchor | 字约 160 | 禁止把链路画成等宽五格 |
| 6 | 三个设计决定 | content | supporting | valley | 三栏白底描边 | 无 | — | 字约 260 | 禁止深蓝实色三卡并列 |
| 7 | 规则来自人工复查 | content | supporting | valley | 左折线 + 右判据清单 | Chart(折线 P/R) | evidence | 字约 240 | 禁止只有曲线不落判据 |
| 8 | 实时性 | content | supporting | valley | 左柱状分项 + 右指标表 | Chart(柱状) | evidence | 字约 180 | 禁止分项 P95 相加 |
| 9 | 质量：三种口径 | content | supporting | valley | 分段表 + 口径警示条 | Table | evidence | 字约 200 | 禁止把开发口径写成"达标" |
| 10 | 008 无偏盲审：0 TP | content | hero | peak | SVG 双轨时间轴 + 红 KPI | L1 SVG 时间轴（占 70%） | anchor | 字约 170 | 禁止用文字描述代替时间轴 |
| 11 | 全量 16 课与成本 | content | supporting | valley | 左柱状逐课 + 右成本 KPI | Chart(柱状) | evidence | 字约 170 | 禁止只报平均数不提三课超线 |
| 12 | 交付物与一条命令复现 | content | supporting | valley | 左 CodeBlock + 右五类清单 | CodeBlock | evidence | 字约 180 | 禁止只列文件不写命令 |
| 13 | 复盘：五个坑 | content | supporting | valley | 五行编号清单 + 结论条 | 无 | — | 字约 220 | 禁止写成"经验总结"式空话 |
| 14 | 未解决与下一步 | content | supporting | valley | 三块（问题/判据/谁做） | Table | evidence | 字约 190 | 禁止只写"继续优化" |
| 15 | 方法① 我带来的东西 | section | transition | transition | 左 SVG 三层载体 + 右四原则 | L1 SVG 分层图 | anchor | 字约 170 | 禁止把规则数当成果吹 |
| 16 | 方法② 它怎么被验证 | content | supporting | valley | SVG 时间线 + 修复清单 | L1 SVG 时间线 | anchor | 字约 200 | 禁止说"经过大量测试" |
| 17 | 方法③ Codex 与 WorkBuddy | content | supporting | valley | 左右两区对比表 | Table | evidence | 字约 190 | 禁止 50:50 均分无主次 |
| 18 | 方法④ 并行怎么真做 | content | supporting | valley | PA 四行表 + 收益 KPI | Table | evidence | 字约 210 | 禁止只说"并行提效"不给数 |
| 19 | 方法⑤ 三个反模式 | content | supporting | valley | 三段式（场景/后果/判据） | 无 | — | 字约 230 | 禁止把反模式写成优点 |
| 20 | 方法⑥ 上下文治理 | content | supporting | valley | 症状→解法 表 | Table | evidence | 字约 200 | 禁止泛谈"上下文很重要" |
| 21 | 这套方法值多少 | content | hero | peak | 当下 / 长期 两区 + 结论条 | 无 | — | 字约 170 | 禁止把"用了 AI"当价值 |
| 22 | 收尾 | ending | hero | peak | 三句 + 一句边界 | 无 | — | 字约 110 | 禁止致谢套话与落款块 |
