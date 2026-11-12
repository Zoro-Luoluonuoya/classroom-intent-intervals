#!/usr/bin/env python3
"""答辩材料体检：拦住「不该给评审看」的内部话术与实现细节。

为什么要有这个脚本：
    答辩包里放过「建议按以下顺序推进」「汇报时分开写」「凭据只在本机 .env」
    这类句子——它们在项目内部完全正常，但对着评审念就会显得没交付完、
    甚至暴露内部流程。人工通读 11 份文档必然会漏，所以做成机械检查。

检查范围：`答辩/**/*.md`
判定口径：命中下列任一模式即失败，附原因与定位；修复后重跑应为 0。

用法：
    python3 scripts/check_defense_pack.py
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PACK = ROOT / "答辩"

# (模式, 原因, 建议改法, 是否只查 md)
DENY = [
    (r"\.env\b", "暴露本机环境文件", "改成「本机环境变量」", False),
    (r"汇报时", "对内汇报指令，不是结论", "改成口径陈述，如「三类口径分开报告」", False),
    (r"建议按以下顺序|按以下顺序推进|建议按优先级", "对内工作安排的口吻", "改成「后续工作按优先级分四步」并写成陈述句", False),
    (r"内部排期|内部使用|内部资料|仅限内部|内部版", "出现「内部」字样", "删掉内部限定词", False),
    (r"用户下达|本助手|给我看|不要发给|别发给", "协作内部话术", "删掉，改成对读者的陈述", True),
    (r"你第一句|你该|你要先", "对读者的教学口吻", "改成中性表述，如「一句话口径」", True),
    (r"待定|待确认", "未决状态，读起来像没做完", "改成「已确认（日期）」并给出依据", False),
    (r"gitignore|\.bak\b", "仓库整理细节，评审不关心", "只说结果，不写工具与备份", False),
    (r"\bTODO\b|\bFIXME\b|待填|待补|占位符|XXX", "未完成占位", "补全内容或删除该行", False),
    (r"不要写进|不能给|别放进去", "内部提醒", "删掉", False),
    (r"本地实跑|已落盘|落盘产物|不补算|本报告只引用|报告即凭证|答辩现场不需要重跑|git log",
     "把自己怎么攒证据的过程写给评审看", "删掉，只留结论与数字", False),
]


def _plain(path: Path) -> str:
    """HTML 先剥标签再看文字，否则内容藏在 <p> 里查不到。"""
    text = path.read_text(encoding="utf-8", errors="ignore")
    if path.suffix == ".html":
        text = re.sub(r"<(script|style)[^>]*>.*?</\1>", "", text, flags=re.S)
        text = re.sub(r"<[^>]+>", "\n", text)
    return text


def scan(pack: Path = PACK):
    hits = []
    targets = sorted(pack.rglob("*.md")) + sorted(pack.rglob("*.html"))
    for path in targets:
        text = _plain(path)
        for lineno, line in enumerate(text.splitlines(), 1):
            is_md = path.suffix == ".md"
            for pat, why, how, md_only in DENY:
                if md_only and not is_md:
                    continue
                m = re.search(pat, line)
                if m:
                    try:
                        shown = str(path.relative_to(ROOT))
                    except ValueError:      # 单测传入临时目录
                        shown = str(path)
                    hits.append((shown, lineno, m.group(0), why, how, line.strip()[:110]))
    return hits


def main() -> int:
    hits = scan()
    files = len(list(PACK.rglob("*.md"))) + len(list(PACK.rglob("*.html")))
    print(f"检查 {files} 份答辩材料（md + html）")
    if not hits:
        print("✅ 未发现内部话术")
        return 0
    print(f"❌ {len(hits)} 处：\n")
    for f, ln, word, why, how, ctx in hits:
        print(f"  {f}:{ln}  「{word}」 — {why}")
        print(f"      {ctx}")
        print(f"      → {how}")
    return 1


if __name__ == "__main__":
    sys.exit(main())
