# pptx-源：答辩 PPT 的可编辑源

> 成品是上一层的 `答辩-课堂互动意图区间识别.pptx`（28 页）；这里是它的源文件，
> 改 PPT 就改这里的 `.slide`，再重新导出。快照时间：2026-11-13 00:09。

## 目录

| 文件 | 说明 |
| --- | --- |
| `DESIGN.md` | 版式规范：栏宽、字号（正文 ≥18 / 表格 16 / 脚注 14）、配色、页脚样式 |
| `slides/01.slide … 28.slide` | 逐页源码，一页一个文件，与成品页码一一对应 |

## 改 PPT 的流程

1. 改对应页的 `slides/NN.slide`（只动文字，版式照 `DESIGN.md`）；
2. 写回并导出：`slidep upsert-dsl 答辩-课堂互动意图区间识别.pptx --dsl-file slides/NN.slide --page-index NN-1`；
3. 逐页 `slidep lint` 确认 0 诊断，总页数不变；
4. 把导出的 pptx 覆盖上一层同名文件，保持成品与源一致。
