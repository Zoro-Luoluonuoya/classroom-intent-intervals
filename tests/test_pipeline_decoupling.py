from __future__ import annotations

import tempfile
import threading
import unittest
from pathlib import Path

from classroom_intent.models import (
    ACTION_CANDIDATE,
    AnalysisDecision,
    TranscriptSegment,
)
from classroom_intent.pipeline import Pipeline
from classroom_intent.store import CourseStore


class _SlowAnalyzer:
    def __init__(
        self, started: threading.Event, release: threading.Event
    ) -> None:
        self.started = started
        self.release = release

    def analyze(self, segment, history):
        self.started.set()
        if not self.release.wait(timeout=2.0):
            raise TimeoutError("测试未释放分析线程")
        return AnalysisDecision(
            action=ACTION_CANDIDATE,
            intent_types=("invite_answer_unspecified",),
            confidence=0.9,
        )


class _CountingAsr:
    connection_count = 1

    def __init__(self, segments) -> None:
        self.segments = list(segments)
        self.produced = 0
        self.produced_all = threading.Event()

    def iter_segments(self):
        for segment in self.segments:
            self.produced += 1
            if self.produced == len(self.segments):
                self.produced_all.set()
            yield segment


class PipelineDecouplingTests(unittest.TestCase):
    def test_asr_keeps_producing_while_analyzer_is_blocked(self) -> None:
        segments = [
            TranscriptSegment(
                course_id="course_async",
                voice_id="v1",
                index=index,
                start_ms=index * 60_000,
                end_ms=(index + 1) * 60_000,
                text=f"第{index}个问题，谁来回答？",
                stable=True,
            )
            for index in range(4)
        ]
        asr = _CountingAsr(segments)
        analyzer_started = threading.Event()
        release_analyzer = threading.Event()
        result_holder = {}

        with tempfile.TemporaryDirectory() as root:
            pipeline_holder = {}

            def run_pipeline() -> None:
                store = CourseStore(Path(root), "course_async")
                pipeline = Pipeline(store=store)
                pipeline_holder["pipeline"] = pipeline
                try:
                    result_holder["result"] = pipeline.run_stream(
                        course_id="course_async",
                        asr=asr,
                        analyzer=_SlowAnalyzer(analyzer_started, release_analyzer),
                        source_path="mock://course",
                        source_sha256="0" * 64,
                        audio_duration_ms=240_000,
                    )
                finally:
                    store.close()

            thread = threading.Thread(target=run_pipeline, name="pipeline-test")
            thread.start()
            try:
                self.assertTrue(analyzer_started.wait(timeout=1.0))
                self.assertTrue(
                    asr.produced_all.wait(timeout=1.0),
                    "分析阻塞时 ASR 未继续产出后续片段",
                )
            finally:
                release_analyzer.set()
                thread.join(timeout=3.0)

        self.assertFalse(thread.is_alive())
        self.assertEqual(result_holder["result"].status, "completed")
        self.assertEqual(result_holder["result"].event_count, 1)
        self.assertEqual(
            pipeline_holder["pipeline"].runtime_stats["asr_queue_size"], 0
        )


if __name__ == "__main__":
    unittest.main()
