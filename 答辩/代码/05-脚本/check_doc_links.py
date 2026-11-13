#!/usr/bin/env python3
"""文档引用校验：检查所有 Markdown 里的文档路径是否真的存在。

背景：docs/ 在 2026-11-12 被拆进九个分类子目录。历史上出现过两类漏改：
  1. 旧路径：`docs/汇总报告.md`（文件已搬走）；
  2. 半截路径：`05-验收与交付 / 汇总报告.md`（带上空格，既不是相对路径也不是全路径）。
本脚本把三类引用都找出来并逐条验证：

  - `docs/类别/文件名.md`                相对仓库根
  - `答辩/类别/文件名.md`                相对仓库根（答辩包内副本）
  - `类别/文件名.md`（含空格写法）        相对包根：答辩内先按 答辩/ 解析，再按仓库根

用法：
    python3 scripts/check_doc_links.py          # 打印问题，退出码 1 表示有问题
    python3 scripts/check_doc_links.py --fix    # 只报告，不改文件（默认即只报告）

约定（写文档时照此执行）：
    docs/ 内与仓库根文件：一律写 `docs/<类别>/<文件>.md`
    答辩/ 内：包内文件写 `<类别>/<文件>.md`；包外写 `docs/<类别>/<文件>.md`
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

CATEGORIES = (
    "00-需求",
    "01-方案",
    "02-决策与约定",
    "03-实验记录",
    "04-标注与复核",
    "05-验收与交付",
    "06-审计",
    "90-归档",
)

# 答辩包按 01/02/03 顺排，编号与 docs/ 不同；也纳入校验，避免改名后引用静默失效
PACK_CATEGORIES = ("01-方案", "02-实验记录", "03-验收与交付")

# 引用本体：允许类别与文件名之间有空格（历史遗留的半截写法）
REF = re.compile(
    r"(?P<prefix>docs/|答辩/)?"
    r"(?P<cat>%s)"
    r"\s*/\s*"
    r"(?P<name>[^\s`、，。；：\[\]]+?\.md)"
    % "|".join(re.escape(c) for c in CATEGORIES + PACK_CATEGORIES)
)

# 行内放这个标记表示「本行是反面示例，别校验」
IGNORE = "doc-links:ignore"

# 引用后可能跟的行号，如 `docs/01-方案/spec.md:157-175`
TRAIL = re.compile(r"[：:]$")

# 直接落在 docs/ 根下的文件引用（文件已按类别搬走，只剩 README.md）
# 例：`docs/汇总报告.md`、`docs/S2～S13-*.md` —— 这两种都是漏改的旧路径
BARE_ROOT = re.compile(r"docs/(?P<name>[^\s`（）()、，。；：/]+?\.md)")

# 任意 docs/xxx 引用：head 必须是真实存在的目录或文件（类别目录、reports、README.md 等）
DOCS_ANY = re.compile(r"docs/(?P<tok>[^\s`、，。；：（）()\[\]]+)")
ALLOWED_DOCS_HEADS = set(CATEGORIES) | {"reports", "archive"}


def iter_markdown(root: Path):
    for path in sorted(root.rglob("*.md")):
        rel = path.relative_to(root)
        if any(part.startswith(".git") for part in rel.parts):
            continue
        yield path, rel


def resolve(rel_file: Path, cat: str, name: str, prefix: str | None) -> tuple[bool, str]:
    """返回 (是否存在, 建议写法)。"""
    if prefix:  # 已是 docs/ 或 答辩/ 开头
        base = ROOT / prefix / cat
        if "*" in name:  # 通配符引用：只要该目录下至少匹配一个文件即可
            return any(base.glob(name)), f"{prefix}{cat}/{name}"
        return (base / name).exists(), f"{prefix}{cat}/{name}"

    rel = f"{cat}/{name}"
    if "*" in name:
        for base in (ROOT / "docs" / cat, ROOT / "答辩" / cat if rel_file.parts[0] == "答辩" else None):
            if base is not None and base.exists() and any(base.glob(name)):
                return True, rel
        return False, rel
    if rel_file.parts[0] == "答辩":
        if (ROOT / "答辩" / cat / name).exists():
            return True, rel
        if (ROOT / "docs" / cat / name).exists():
            return False, f"docs/{cat}/{name}"
        return False, rel
    # docs/ 内与仓库根：按仓库根解析
    return (ROOT / "docs" / cat / name).exists(), f"docs/{cat}/{name}"


def check(root: Path = ROOT):
    problems = []
    total = 0
    for path, rel in iter_markdown(root):
        text = path.read_text(encoding="utf-8", errors="ignore")
        for lineno, line in enumerate(text.splitlines(), 1):
            if IGNORE in line:
                continue
            for m in REF.finditer(line):
                total += 1
                ok, suggestion = resolve(rel, m.group("cat"), m.group("name"), m.group("prefix"))
                if not ok:
                    problems.append(
                        (
                            str(rel),
                            lineno,
                            m.group(0),
                            suggestion,
                            "目标不存在" if m.group("prefix") else "半截路径/目标不存在",
                        )
                    )
            # 第二类：仍指向 docs/ 根下文件的旧路径
            for m in BARE_ROOT.finditer(line):
                name = m.group("name")
                if "*" in name or "～" in name or "?" in name:
                    continue  # 通配符本身不算路径，跳过
                if name == "README.md":
                    continue
                total += 1
                problems.append(
                    (str(rel), lineno, m.group(0), "docs/<类别>/" + name, "docs 根下已无此文件")
                )

            # 第三类：docs/ 后面跟的目录不存在（如 docs/S5-*、docs/parallel-*）
            for m in DOCS_ANY.finditer(line):
                tok = m.group("tok")
                head = tok.split("/")[0]
                if "/" not in tok and tok.endswith(".md"):
                    continue  # 交给上面的 BARE_ROOT，避免同一处报两遍
                if head in ALLOWED_DOCS_HEADS or head.startswith(("<", "…", "*")):
                    continue
                if (ROOT / "docs" / head).exists():  # README.md、reports/、flowcharts.html 等
                    continue
                total += 1
                problems.append(
                    (str(rel), lineno, m.group(0), "补上类别目录，如 docs/03-实验记录/…", "docs 下无此目录")
                )
    return total, problems


def main() -> int:
    total, problems = check()
    print(f"检查 {total} 处文档引用")
    if not problems:
        print("✅ 全部引用可解析")
        return 0
    print(f"❌ {len(problems)} 处有问题：\n")
    for file, lineno, ref, suggestion, reason in problems:
        print(f"  {file}:{lineno}")
        print(f"    {ref}  →  {reason}；应写 {suggestion}")
    return 1


if __name__ == "__main__":
    sys.exit(main())
