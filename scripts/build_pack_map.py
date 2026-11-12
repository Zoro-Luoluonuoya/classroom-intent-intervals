#!/usr/bin/env python3
"""生成答辩包专用的《需求导航图》：只收录包内文档，单文件、可独立分发。

与 docs/需求导航图.html 的区别：
    docs 版内嵌 67 份（含协作约定、审计、归档等内部材料），给导师看不合适；
    本脚本把根目录指向 答辩/，只收包内的十几份，页内链接不会指向未随包发放的资料。

用法：
    python3 scripts/build_pack_map.py
产物：
    答辩/需求导航图.html
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from scripts import build_req_map as b  # noqa: E402


def main() -> int:
    root = b.ROOT / "答辩"
    b.PACK_ONLY = True
    b.DOCS = root
    b.SRC = root / "05-验收与交付" / "需求对照-交付物索引.md"
    b.OUT = root / "需求导航图.html"

    if not b.SRC.exists():
        print(f"❌ 找不到需求对照表：{b.SRC}")
        return 1

    text = b.build()
    b.OUT.write_text(text, encoding="utf-8")

    import re

    anchors = set(re.findall(r'id="(d-[^"]+)"', text))
    hrefs = re.findall(r'href="(#d-[^"]+)"', text)
    dead = sorted({h[1:] for h in hrefs} - anchors)
    size = len(text.encode("utf-8"))
    print(f"已生成 {b.OUT.relative_to(b.ROOT)}（{size/1024:.0f} KB，{len(anchors)} 份文档，{len(hrefs)} 个页内链接）")
    if dead:
        print("❌ 指向不存在的锚点：", dead[:5])
        return 1
    print("✅ 所有页内链接都能落地")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
