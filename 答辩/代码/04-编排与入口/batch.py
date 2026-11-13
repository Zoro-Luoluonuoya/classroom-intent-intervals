"""S3 批处理骨架：课程级任务、并发隔离、失败汇总与断点跳过。

真实 ASR worker 由上层注入；本模块不依赖凭据，可用 fake worker 完整测试。
"""

from __future__ import annotations

import json
import os
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, List, Optional, Sequence

from .audio_qc import parse_audio_index
from .models import utc_now
from .store import _safe_course_dirname


@dataclass(frozen=True)
class CourseJob:
    course_id: str
    audio_path: str
    audio_duration_ms: int
    seq: str = ""

    def to_dict(self) -> dict:
        return {
            "course_id": self.course_id,
            "audio_path": self.audio_path,
            "audio_duration_ms": self.audio_duration_ms,
            "seq": self.seq,
        }


@dataclass
class CourseOutcome:
    course_id: str
    status: str
    event_count: int = 0
    elapsed_ms: int = 0
    error: str = ""

    def to_dict(self) -> dict:
        return {
            "course_id": self.course_id,
            "status": self.status,
            "event_count": self.event_count,
            "elapsed_ms": self.elapsed_ms,
            "error": self.error,
        }


@dataclass
class BatchReport:
    started_at: str
    ended_at: str
    concurrency: int
    outcomes: List[CourseOutcome] = field(default_factory=list)

    def count(self, status: str) -> int:
        return sum(1 for item in self.outcomes if item.status == status)

    def to_dict(self) -> dict:
        return {
            "started_at": self.started_at,
            "ended_at": self.ended_at,
            "concurrency": self.concurrency,
            "total": len(self.outcomes),
            "completed": self.count("completed"),
            "failed": self.count("failed"),
            "partial": self.count("partial"),
            "skipped": self.count("skipped"),
            "outcomes": [item.to_dict() for item in self.outcomes],
            "failures": [
                item.to_dict()
                for item in self.outcomes
                if item.status in {"failed", "partial"}
            ],
        }


Worker = Callable[[CourseJob], CourseOutcome]


def load_jobs(index_path: Path, raw_dir: Path) -> List[CourseJob]:
    jobs: List[CourseJob] = []
    for item in parse_audio_index(index_path):  # type: ignore[arg-type]
        jobs.append(
            CourseJob(
                course_id=item.course_id,
                audio_path=str(Path(raw_dir) / item.filename),
                audio_duration_ms=int(round(item.duration_s * 1000)),
                seq=item.seq,
            )
        )
    return jobs


class BatchRunner:
    def __init__(
        self,
        run_root: Path,
        jobs: Sequence[CourseJob],
        worker: Worker,
        concurrency: int = 2,
        resume: bool = True,
        progress: Optional[Callable[[CourseOutcome], None]] = None,
    ) -> None:
        if not 1 <= concurrency <= 8:
            raise ValueError("concurrency 必须在 1 到 8 之间")
        self.run_root = Path(run_root)
        self.jobs = list(jobs)
        self.worker = worker
        self.concurrency = concurrency
        self.resume = resume
        self.progress = progress

    def _completed_course(self, job: CourseJob) -> bool:
        manifest = self.run_root / _safe_course_dirname(job.course_id) / "manifest.json"
        if not manifest.exists():
            return False
        try:
            payload = json.loads(manifest.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return False
        return payload.get("status") == "completed"

    def run(self) -> BatchReport:
        report = BatchReport(
            started_at=utc_now(), ended_at="", concurrency=self.concurrency
        )
        pending: List[CourseJob] = []
        for job in self.jobs:
            if self.resume and self._completed_course(job):
                report.outcomes.append(CourseOutcome(course_id=job.course_id, status="skipped"))
            else:
                pending.append(job)


        def execute(job: CourseJob) -> CourseOutcome:
            started = time.perf_counter()
            try:
                outcome = self.worker(job)
                if not isinstance(outcome, CourseOutcome):
                    raise TypeError("worker 必须返回 CourseOutcome")
                outcome.elapsed_ms = outcome.elapsed_ms or int(
                    (time.perf_counter() - started) * 1000
                )
                return outcome
            except Exception as exc:  # 单课失败不能拖垮批处理
                return CourseOutcome(
                    course_id=job.course_id,
                    status="failed",
                    elapsed_ms=int((time.perf_counter() - started) * 1000),
                    error=f"{type(exc).__name__}: {str(exc)[:300]}",
                )

        with ThreadPoolExecutor(max_workers=self.concurrency) as pool:
            futures = {pool.submit(execute, job): job for job in pending}
            for future in as_completed(futures):
                outcome = future.result()
                report.outcomes.append(outcome)
                if self.progress is not None:
                    self.progress(outcome)

        report.outcomes.sort(key=lambda item: item.course_id)
        report.ended_at = utc_now()
        self._write_report(report)
        return report

    def _write_report(self, report: BatchReport) -> None:
        self.run_root.mkdir(parents=True, exist_ok=True)
        target = self.run_root / "batch_manifest.json"
        tmp = target.with_suffix(".json.tmp")
        with tmp.open("w", encoding="utf-8", newline="\n") as handle:
            json.dump(report.to_dict(), handle, ensure_ascii=False, indent=2)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        tmp.replace(target)
