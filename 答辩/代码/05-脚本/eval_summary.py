#!/usr/bin/env python3
"""把 data/labels/*_eval_*.json 汇总成一张可读的实验表。

为什么需要：指标散在十几个 json 里，每个只记自己那一版；导师问"现在到多少了"时
要一个个打开算。这个脚本把它们并成一张表，并且强制显示**样本量**——18 个正例上的
94% 和 200 个正例上的 94% 不是一回事，不标样本量的百分比会误导人。

用法：
    python3 scripts/eval_summary.py              # 打印到终端
    python3 scripts/eval_summary.py --write      # 同时写 docs/03-实验记录/实验记录-017.md
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional

ROOT = Path(__file__).resolve().parent.parent
LABELS = ROOT / "data" / "labels"
DOC = ROOT / "docs" / "实验记录-017.md"

TARGET_P = 0.90
TARGET_R = 0.85

# 数据段的中文名与用途说明
SPLIT_META = {
    "0-600s": ("开发集 0–600s", "调 Prompt 与规则用过，已被反复使用"),
    "600-1200s": ("留出集 600–1200s", "本应只评一次，实际已评多版，需新盲测"),
}


def load_rows() -> List[Dict[str, object]]:
    rows: List[Dict[str, object]] = []
    for path in sorted(LABELS.glob("*_eval_*.json")):
        # 文件名形如 017_600-1200s_eval_refine2.json
        name = path.stem
        if "_eval_" not in name:
            continue
        head, variant = name.split("_eval_", 1)
        split = head.split("_", 1)[1] if "_" in head else head
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            print("跳过 %s：%s" % (path.name, exc), file=sys.stderr)
            continue
        overall = data.get("overall") or {}
        rows.append(
            {
                "split": split,
                "variant": variant,
                "positives": data.get("positives"),
                "segments": data.get("segments"),
                "tp": overall.get("tp"),
                "fp": overall.get("fp"),
                "fn": overall.get("fn"),
                "precision": overall.get("precision"),
                "recall": overall.get("recall"),
                "pred": data.get("pred"),
                "labels": data.get("labels"),
                "mtime": path.stat().st_mtime,
                "file": path.name,
            }
        )
    return rows


def pct(value: Optional[float]) -> str:
    if value is None:
        return "-"
    return "%.1f%%" % (value * 100)


def verdict(row: Dict[str, object]) -> str:
    p, r = row["precision"], row["recall"]
    if p is None or r is None:
        return "-"
    if p >= TARGET_P and r >= TARGET_R:
        return "双线达标"
    if p >= TARGET_P:
        return "召回不足"
    if r >= TARGET_R:
        return "精确率不足"
    return "均未达标"


def rel_path(path: object) -> str:
    """把评估文件里的绝对路径转成仓库相对路径，便于写进文档。"""
    if not path:
        return "-"
    try:
        return str(Path(str(path)).resolve().relative_to(ROOT))
    except (OSError, ValueError):
        return str(path)


def replay_segments_path(pred_path: object) -> Optional[str]:
    """从 replay run 的 summary.json 读取 ASR 输入片段路径。"""
    if not pred_path:
        return None
    summary = Path(str(pred_path)).parent / "summary.json"
    try:
        data = json.loads(summary.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    value = data.get("segments_path")
    return str(value) if value else None


def combined_refine2_section(rows: List[Dict[str, object]]) -> List[str]:
    """记录 refine2 的片段级合并指标，并说明与留出集单报的口径差异。

    91.7%/86.8% 经常被单独引用；如果不写清楚它是 38 个正例的合并微平均，
    很容易和留出集单报的 94.4%/85.0% 混成两次独立实验。
    """
    by_split = {str(r["split"]): r for r in rows if r["variant"] == "refine2"}
    if "0-600s" not in by_split or "600-1200s" not in by_split:
        return []

    dev = by_split["0-600s"]
    held = by_split["600-1200s"]
    tp = int(dev["tp"]) + int(held["tp"])
    fp = int(dev["fp"]) + int(held["fp"])
    fn = int(dev["fn"]) + int(held["fn"])
    positives = int(dev["positives"]) + int(held["positives"])
    precision = tp / (tp + fp) if tp + fp else None
    recall = tp / (tp + fn) if tp + fn else None

    pred = dev.get("pred") or held.get("pred")
    asr_input = replay_segments_path(pred)
    lines: List[str] = []
    lines.append("### 片段级合并指标（refine2）")
    lines.append("")
    lines.append(
        "> 口径：**片段级**，不是事件级。预测来源 run：`%s`；ASR 输入：`%s`。"
        % (rel_path(pred), rel_path(asr_input))
    )
    lines.append("")
    lines.append("| 集合 | 正例 | TP | FP | FN | Precision | Recall |")
    lines.append("| --- | ---: | ---: | ---: | ---: | ---: | ---: |")
    for title, row in (("开发集 0–600s", dev), ("留出集 600–1200s", held)):
        lines.append(
            "| %s | %s | %s | %s | %s | %s | %s |"
            % (
                title,
                row["positives"],
                row["tp"],
                row["fp"],
                row["fn"],
                pct(row["precision"]),
                pct(row["recall"]),
            )
        )
    lines.append(
        "| 合并（开发集 + 留出集） | %d | %d | %d | %d | %s | %s |"
        % (positives, tp, fp, fn, pct(precision), pct(recall))
    )
    lines.append("")
    lines.append("口径差异：")
    lines.append("")
    lines.append(
        "- `%s / %s` 是开发集与留出集合并后的微平均（%d 个正例，TP/FP/FN 相加后重算），"
        "不是两个子集百分比的算术平均。" % (pct(precision), pct(recall), positives)
    )
    lines.append(
        "- `%s / %s` 只是留出集 600–1200s 的 %s 个正例，不包含开发集的 %s 个正例。"
        % (pct(held["precision"]), pct(held["recall"]), held["positives"], dev["positives"])
    )
    lines.append(
        "- 两者使用同一份 `refine2` 回放结果；差异来自统计范围，不是模型或阈值不同，"
        "不能当作两次独立实验。"
    )
    lines.append("- 两者都是片段级；事件级 P/R 仍需事件级冻结标注后才能计算。")
    lines.append("")
    return lines


def to_markdown(rows: List[Dict[str, object]]) -> str:
    now = datetime.now().strftime("%Y-%m-%d %H:%M")
    lines: List[str] = []
    lines.append("> 人工判定口径与依据见 [docs/04-标注与复核/标注口径-017-人工判定.md](标注口径-017-人工判定.md)。")
    lines.append("")
    lines.append("# 017 课程实验记录（自动生成）")
    lines.append("")
    lines.append("> 生成时间：%s，数据来源：`data/labels/*_eval_*.json`" % now)
    lines.append("> 重跑命令：`python3 scripts/eval_summary.py --write`")
    lines.append("")
    lines.append("## 一、验收线")
    lines.append("")
    lines.append("- Precision ≥ %.0f%%" % (TARGET_P * 100))
    lines.append("- Recall ≥ %.0f%%" % (TARGET_R * 100))
    lines.append("- 三类分别统计，另报总体微平均（当前样本只命中 `invite_answer_unspecified` 一类）")
    lines.append("")

    by_split: Dict[str, List[Dict[str, object]]] = {}
    for row in rows:
        by_split.setdefault(str(row["split"]), []).append(row)

    lines.append("## 二、各版本指标")
    lines.append("")
    for split in sorted(by_split):
        title, note = SPLIT_META.get(split, (split, ""))
        lines.append("### %s" % title)
        if note:
            lines.append("")
            lines.append("> %s" % note)
        lines.append("")
        lines.append("| 版本 | 正例数 | 片段数 | TP | FP | FN | Precision | Recall | 结论 |")
        lines.append("| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |")
        for row in sorted(by_split[split], key=lambda r: r["mtime"]):
            lines.append(
                "| %s | %s | %s | %s | %s | %s | %s | %s | %s |"
                % (
                    row["variant"],
                    row["positives"],
                    row["segments"],
                    row["tp"],
                    row["fp"],
                    row["fn"],
                    pct(row["precision"]),
                    pct(row["recall"]),
                    verdict(row),
                )
            )
        lines.append("")

    lines.extend(combined_refine2_section(rows))
    lines.extend(risk_section(rows))
    return "\n".join(lines)


def risk_section(rows: List[Dict[str, object]]) -> List[str]:
    """把「数字好看但不可信」的风险写进文档，避免被当成结论。"""
    positives = sorted({r["positives"] for r in rows if r["positives"]})
    min_pos = positives[0] if positives else 0
    step = (1.0 / min_pos * 100) if min_pos else 0
    variants: Dict[str, set] = {}
    for row in rows:
        variants.setdefault(str(row["split"]), set()).add(row["variant"])

    lines: List[str] = []
    lines.append("## 三、必须随数字一起说明的风险")
    lines.append("")

    seq = 1
    lines.append(
        "%d. **样本极小**：单个数据集只有 %s 个正例，一条判定误差约 %.1f 个百分点。"
        "在这种量级上，\"94%%\" 与 \"89%%\" 可能只是同一个模型多错一条。"
        % (seq, min_pos or "-", step)
    )
    for split, names in sorted(variants.items()):
        if len(names) < 2:
            continue
        seq += 1
        title = SPLIT_META.get(split, (split, ""))[0]
        if split.startswith("0-"):
            lines.append(
                "%d. **%s 被反复用于调参**（共 %d 版：%s）。用于开发是正常的，"
                "但它只能说明「调过之后能到多少」，不能当作泛化能力的证据。"
                % (seq, title, len(names), "、".join(sorted(names)))
            )
        else:
            lines.append(
                "%d. **%s 已被使用 %d 次**（%s）。它不再是干净的留出集，"
                "继续在上面调参等于过拟合；下一次评估必须换未用过的音频。"
                % (seq, title, len(names), "、".join(sorted(names)))
            )
    seq += 1
    lines.append(
        "%d. **只覆盖 1 节课的前 20 分钟**。17 节课中另外 16 节、以及本节 1200s 之后，"
        "都还没有任何标注，跨课程稳定性未知。" % seq
    )
    seq += 1
    lines.append(
        "%d. **只有一类事件出现过**。当前标注样本里全部是 `invite_answer_unspecified`，"
        "明确邀请举手、明确要求起立两类还没有正例，分类指标无法评估。" % seq
    )
    lines.append("")
    lines.append("## 四、下一步建议")
    lines.append("")
    lines.append("1. 切一段**从未用过**的音频（本节 1200s 之后，或另一节课）做盲测，只记录不调参；")
    lines.append("2. 盲测达标后，先跑 3–5 节课的小批，观察跨课程波动，而不是直接全量 17 节；")
    lines.append("3. 标注时补齐另外两类事件的正例，否则分类指标永远只有一类；")
    lines.append("4. 报告里每个百分比都要带样本量，供复核。")
    lines.append("")
    return lines


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="汇总 017 实验指标")
    parser.add_argument("--write", action="store_true", help="写入 docs/03-实验记录/实验记录-017.md")
    args = parser.parse_args(argv)

    rows = load_rows()
    if not rows:
        print("data/labels/ 下没有找到 *_eval_*.json", file=sys.stderr)
        return 2

    markdown = to_markdown(rows)
    print(markdown)

    if args.write:
        DOC.parent.mkdir(parents=True, exist_ok=True)
        DOC.write_text(markdown, encoding="utf-8")
        print("\n已写入 %s" % DOC, file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
