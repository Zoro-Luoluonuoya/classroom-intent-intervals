"""17 节课原始音频的完整性/参数质检。"""

from __future__ import annotations

import csv
import hashlib
import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional


@dataclass(frozen=True)
class IndexedAudio:
    seq: str
    filename: str
    course_id: str
    duration_s: float
    size_mb: float
    md5: str


@dataclass
class AudioCheck:
    course_id: str
    filename: str
    path: str
    exists: bool = False
    md5_ok: Optional[bool] = None
    size_ok: Optional[bool] = None
    duration_ok: Optional[bool] = None
    actual_md5: str = ""
    actual_size_mb: Optional[float] = None
    actual_duration_s: Optional[float] = None
    sample_rate: Optional[int] = None
    channels: Optional[int] = None
    data_format: str = ""
    problems: List[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return self.exists and not self.problems

    def to_dict(self) -> dict:
        return {
            "course_id": self.course_id,
            "filename": self.filename,
            "path": self.path,
            "exists": self.exists,
            "ok": self.ok,
            "md5_ok": self.md5_ok,
            "size_ok": self.size_ok,
            "duration_ok": self.duration_ok,
            "actual_md5": self.actual_md5,
            "actual_size_mb": self.actual_size_mb,
            "actual_duration_s": self.actual_duration_s,
            "sample_rate": self.sample_rate,
            "channels": self.channels,
            "data_format": self.data_format,
            "problems": list(self.problems),
        }


def parse_audio_index(path: Path) -> List[IndexedAudio]:
    rows: List[IndexedAudio] = []
    with Path(path).open("r", encoding="utf-8-sig", newline="") as handle:
        for raw in csv.DictReader(handle):
            if not raw.get("文件名"):
                continue
            rows.append(
                IndexedAudio(
                    seq=str(raw.get("序号", "")).strip(),
                    filename=str(raw["文件名"]).strip(),
                    course_id=str(raw.get("课程ID", "")).strip(),
                    duration_s=float(raw.get("时长秒", 0) or 0),
                    size_mb=float(raw.get("大小MB", 0) or 0),
                    md5=str(raw.get("MD5", "")).strip().lower(),
                )
            )
    return rows


def file_md5(path: Path, chunk: int = 1 << 20) -> str:
    digest = hashlib.md5()
    with Path(path).open("rb") as handle:
        while True:
            block = handle.read(chunk)
            if not block:
                break
            digest.update(block)
    return digest.hexdigest()


def inspect_media(path: Path) -> Dict[str, object]:
    """用 macOS 自带 afinfo 读取容器/编码参数；不依赖 ffmpeg。"""
    info: Dict[str, object] = {}
    try:
        proc = subprocess.run(
            ["/usr/bin/afinfo", str(path)],
            capture_output=True,
            text=True,
            timeout=30,
        )
    except (OSError, subprocess.TimeoutExpired):
        return info
    text = (proc.stdout or "") + "\n" + (proc.stderr or "")
    match = re.search(r"estimated duration:\s*([0-9.]+)\s*sec", text)
    if match:
        info["duration_s"] = float(match.group(1))
    match = re.search(r"Data format:\s*([^\n]+)", text)
    if match:
        info["data_format"] = match.group(1).strip()
    match = re.search(r"(\d+)\s*ch,\s*(\d+)\s*Hz", text)
    if match:
        info["channels"] = int(match.group(1))
        info["sample_rate"] = int(match.group(2))
    return info


def check_audio(
    raw_dir: Path,
    index: List[IndexedAudio],
    verify_md5: bool = True,
    duration_tolerance_s: float = 1.0,
    size_tolerance_ratio: float = 0.02,
    require_format: str = "AAC",
) -> List[AudioCheck]:
    checks: List[AudioCheck] = []
    for item in index:
        path = Path(raw_dir) / item.filename
        check = AudioCheck(
            course_id=item.course_id,
            filename=item.filename,
            path=str(path),
        )
        check.exists = path.exists()
        if not check.exists:
            check.problems.append("文件不存在")
            checks.append(check)
            continue

        actual_bytes = path.stat().st_size
        check.actual_size_mb = actual_bytes / (1024 * 1024)
        if item.size_mb > 0:
            check.size_ok = (
                abs(check.actual_size_mb - item.size_mb) / item.size_mb
                <= size_tolerance_ratio
            )
            if not check.size_ok:
                check.problems.append(
                    f"大小不符：索引 {item.size_mb:.2f}MB，实际 {check.actual_size_mb:.2f}MB"
                )

        if verify_md5:
            check.actual_md5 = file_md5(path)
            if item.md5:
                check.md5_ok = check.actual_md5 == item.md5
                if not check.md5_ok:
                    check.problems.append("MD5 与索引不一致")

        info = inspect_media(path)
        if "duration_s" in info:
            check.actual_duration_s = float(info["duration_s"])
            check.duration_ok = (
                abs(check.actual_duration_s - item.duration_s) <= duration_tolerance_s
            )
            if not check.duration_ok:
                check.problems.append(
                    f"时长不符：索引 {item.duration_s:.1f}s，实际 {check.actual_duration_s:.1f}s"
                )
        else:
            check.problems.append("afinfo 未读到时长")

        check.channels = info.get("channels")  # type: ignore[assignment]
        check.sample_rate = info.get("sample_rate")  # type: ignore[assignment]
        check.data_format = str(info.get("data_format", ""))
        if check.channels != 1:
            check.problems.append(f"声道数不是 1：{check.channels}")
        if check.sample_rate != 16_000:
            check.problems.append(f"采样率不是 16000：{check.sample_rate}")
        if require_format and check.data_format and require_format.upper() not in check.data_format.upper():
            check.problems.append(f"编码不是 AAC：{check.data_format}")
        checks.append(check)
    return checks


def summarize(checks: List[AudioCheck]) -> dict:
    total_s = sum(item.actual_duration_s or 0 for item in checks)
    return {
        "courses": len(checks),
        "ok": sum(1 for item in checks if item.ok),
        "failed": sum(1 for item in checks if not item.ok),
        "total_duration_s": round(total_s, 3),
        "total_duration_h": round(total_s / 3600, 3),
        "failed_courses": [
            {"course_id": item.course_id, "filename": item.filename, "problems": item.problems}
            for item in checks
            if not item.ok
        ],
    }


def render_markdown(checks: List[AudioCheck]) -> str:
    summary = summarize(checks)
    lines = [
        "# 原始音频质检报告",
        "",
        f"- 课程数：{summary['courses']}",
        f"- 通过：{summary['ok']}；有问题：{summary['failed']}",
        f"- 总时长：{summary['total_duration_h']:.3f} 小时",
        "",
        "| 课程 | 文件 | 结果 | 时长(s) | 采样率 | 声道 | 编码 | 问题 |",
        "| --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for item in checks:
        lines.append(
            "| {course} | {file} | {result} | {duration} | {rate} | {ch} | {fmt} | {problems} |".format(
                course=item.course_id[:8] or "-",
                file=item.filename,
                result="OK" if item.ok else "FAIL",
                duration=f"{item.actual_duration_s:.1f}" if item.actual_duration_s else "-",
                rate=item.sample_rate or "-",
                ch=item.channels or "-",
                fmt="AAC" if "AAC" in item.data_format.upper() else (item.data_format or "-"),
                problems="；".join(item.problems) or "",
            )
        )
    return "\n".join(lines) + "\n"
