#!/usr/bin/env python3
"""17 节课原始音频体检：格式、时长与索引一致性。

为什么需要：验收要求「10（现为 17）节课均从原始音频开始，列出处理失败、数据缺失和
课程尾部未处理的情况」。跑批之前先体检，能把「数据本身有问题」和「代码有问题」分开，
否则批量跑完才发现某节课是 22 kHz 或时长为 0，失败清单会变成一锅粥。

只读 `data/raw/`，不修改任何音频；输出到 `data/qc/`。

用法：
    python3 scripts/audio_qc.py                 # 体检并写报告
    python3 scripts/audio_qc.py --md-only       # 只打印，不写文件
    python3 scripts/audio_qc.py --md5           # additionally 校验 MD5（较慢，默认关闭）
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Dict, List, Optional

ROOT = Path(__file__).resolve().parent.parent
RAW = ROOT / "data" / "raw"
OUT = ROOT / "data" / "qc"

# 接口要求：16 kHz、单声道、16 bit，AAC/MP4 为源容器
EXPECT_SAMPLE_RATE = 16000
EXPECT_CHANNELS = 1
DURATION_TOLERANCE_S = 1.0

FORMAT_RE = re.compile(
    r"Data format:\s+(?P<ch>\d+)\s+ch,\s+(?P<rate>\d+)\s+Hz,\s+(?P<codec>[a-zA-Z0-9]+)"
)
DURATION_RE = re.compile(r"estimated duration:\s+(?P<dur>[\d.]+)\s+sec")
BITRATE_RE = re.compile(r"bit rate:\s+(?P<br>\d+)\s+bits per second")


class AudioInfo(object):
    def __init__(self, path: Path) -> None:
        self.path = path
        self.channels: Optional[int] = None
        self.sample_rate: Optional[int] = None
        self.codec: Optional[str] = None
        self.duration_s: Optional[float] = None
        self.bitrate: Optional[int] = None
        self.error: Optional[str] = None

    @property
    def ok(self) -> bool:
        return self.error is None

    def problems(self) -> List[str]:
        issues = []
        if not self.ok:
            return [self.error or "无法解析"]
        if self.channels != EXPECT_CHANNELS:
            issues.append("声道数 %s（应为 %d）" % (self.channels, EXPECT_CHANNELS))
        if self.sample_rate != EXPECT_SAMPLE_RATE:
            issues.append("采样率 %s（应为 %d）" % (self.sample_rate, EXPECT_SAMPLE_RATE))
        if (self.codec or "").lower() not in ("aac", "mp4a"):
            issues.append("编码 %s（应为 aac）" % self.codec)
        if not self.duration_s or self.duration_s <= 1:
            issues.append("时长为 %s 秒，疑似损坏" % self.duration_s)
        return issues

    def as_dict(self) -> Dict[str, object]:
        return {
            "file": self.path.name,
            "channels": self.channels,
            "sample_rate": self.sample_rate,
            "codec": self.codec,
            "duration_s": self.duration_s,
            "bitrate": self.bitrate,
            "problems": self.problems(),
        }


def probe(path: Path) -> AudioInfo:
    """用 macOS 自带 afinfo 读元数据；不依赖第三方库。"""
    info = AudioInfo(path)
    try:
        out = subprocess.run(
            ["afinfo", str(path)], capture_output=True, text=True, timeout=30
        )
    except FileNotFoundError:
        info.error = "afinfo 不存在（非 macOS 环境）"
        return info
    except subprocess.TimeoutExpired:
        info.error = "afinfo 超时，文件可能损坏"
        return info

    if out.returncode != 0:
        info.error = "afinfo 读取失败：%s" % (out.stderr.strip()[:120] or "未知错误")
        return info

    text = out.stdout
    m = FORMAT_RE.search(text)
    if m:
        info.channels = int(m.group("ch"))
        info.sample_rate = int(m.group("rate"))
        info.codec = m.group("codec")
    m = DURATION_RE.search(text)
    if m:
        info.duration_s = round(float(m.group("dur")), 3)
    m = BITRATE_RE.search(text)
    if m:
        info.bitrate = int(m.group("br"))
    if info.sample_rate is None:
        info.error = "未解析到音频格式，可能是纯视频或无音轨"
    return info


def read_index(path: Path) -> Dict[str, Dict[str, str]]:
    """读 audio_index.csv，返回 文件名 -> 行。"""
    if not path.exists():
        return {}
    rows: Dict[str, Dict[str, str]] = {}
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        for row in csv.DictReader(handle):
            name = (row.get("文件名") or "").strip()
            if name:
                rows[name] = row
    return rows


def md5_of(path: Path) -> str:
    digest = hashlib.md5()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def human(total_s: float) -> str:
    total = int(round(total_s))
    return "%02d:%02d:%02d" % (total // 3600, total % 3600 // 60, total % 60)


def build_report(files: List[Path], with_md5: bool) -> Dict[str, object]:
    index = read_index(RAW / "audio_index.csv")
    infos: List[AudioInfo] = []
    warnings: List[str] = []
    errors: List[str] = []
    md5_seen: Dict[str, str] = {}

    for path in files:
        info = probe(path)
        infos.append(info)
        if not info.ok:
            errors.append("%s：%s" % (path.name, info.error))
            continue
        for issue in info.problems():
            errors.append("%s：%s" % (path.name, issue))

        row = index.get(path.name)
        if not row:
            warnings.append("%s：不在 audio_index.csv 中" % path.name)
        else:
            declared = row.get("时长秒", "").strip()
            try:
                declared_s = float(declared)
            except ValueError:
                declared_s = None
            if declared_s and info.duration_s:
                delta = abs(declared_s - info.duration_s)
                if delta > DURATION_TOLERANCE_S:
                    warnings.append(
                        "%s：索引时长 %.1fs 与实测 %.1fs 不一致（差 %.1fs）"
                        % (path.name, declared_s, info.duration_s, delta)
                    )
            if with_md5:
                actual = md5_of(path)
                declared_md5 = (row.get("MD5") or "").strip().lower()
                if declared_md5 and declared_md5 != actual:
                    errors.append("%s：MD5 与索引不一致（文件被替换过？）" % path.name)
                if actual in md5_seen:
                    warnings.append(
                        "%s 与 %s 内容完全相同（重复文件）" % (path.name, md5_seen[actual])
                    )
                md5_seen[actual] = path.name

    for name in index:
        if name not in {p.name for p in files}:
            warnings.append("%s：索引中存在，但 data/raw/ 下没有该文件" % name)

    total_s = sum(i.duration_s or 0 for i in infos)
    return {
        "generated_at": __import__("datetime").datetime.now().isoformat(timespec="seconds"),
        "file_count": len(files),
        "total_duration_s": round(total_s, 1),
        "total_duration_hms": human(total_s),
        "expected": {
            "sample_rate": EXPECT_SAMPLE_RATE,
            "channels": EXPECT_CHANNELS,
            "codec": "aac",
        },
        "errors": errors,
        "warnings": warnings,
        "files": [i.as_dict() for i in infos],
    }


def to_markdown(report: Dict[str, object]) -> str:
    lines = []
    lines.append("# 原始音频体检报告")
    lines.append("")
    lines.append("> 生成时间：%s" % report["generated_at"])
    lines.append(
        "> 结论：共 %d 个文件，总时长 %s；错误 %d 项，提示 %d 项。"
        % (
            report["file_count"],
            report["total_duration_hms"],
            len(report["errors"]),
            len(report["warnings"]),
        )
    )
    lines.append("")
    lines.append("## 一、逐文件结果")
    lines.append("")
    lines.append("| # | 文件 | 采样率 | 声道 | 编码 | 时长 | 码率 | 结论 |")
    lines.append("| ---: | --- | ---: | ---: | --- | --- | ---: | --- |")
    for n, item in enumerate(report["files"], 1):
        verdict = "正常" if not item["problems"] else "；".join(item["problems"])
        dur = human(item["duration_s"]) if item["duration_s"] else "-"
        lines.append(
            "| %d | %s | %s | %s | %s | %s | %s | %s |"
            % (
                n,
                item["file"],
                item["sample_rate"] or "-",
                item["channels"] or "-",
                item["codec"] or "-",
                dur,
                ("%d kbps" % (item["bitrate"] // 1000)) if item["bitrate"] else "-",
                verdict,
            )
        )
    lines.append("")
    lines.append("## 二、错误（必须处理）")
    lines.append("")
    lines.extend(["- %s" % e for e in report["errors"]] or ["- 无"])
    lines.append("")
    lines.append("## 三、提示（需确认）")
    lines.append("")
    lines.extend(["- %s" % w for w in report["warnings"]] or ["- 无"])
    lines.append("")
    return "\n".join(lines)


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="17 节课原始音频体检")
    parser.add_argument("--md-only", action="store_true", help="只打印不写文件")
    parser.add_argument("--md5", action="store_true", help="校验 MD5（慢）")
    args = parser.parse_args(argv)

    if not RAW.is_dir():
        print("找不到目录：%s" % RAW, file=sys.stderr)
        return 2
    files = sorted(RAW.glob("*.mp4"))
    if not files:
        print("data/raw/ 下没有 mp4 文件", file=sys.stderr)
        return 2

    report = build_report(files, args.md5)
    markdown = to_markdown(report)
    print(markdown)

    if not args.md_only:
        OUT.mkdir(parents=True, exist_ok=True)
        (OUT / "audio_qc.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        (OUT / "audio_qc.md").write_text(markdown, encoding="utf-8")
        print("\n已写入 %s" % (OUT / "audio_qc.md"), file=sys.stderr)

    return 0 if not report["errors"] else 1


if __name__ == "__main__":
    sys.exit(main())
