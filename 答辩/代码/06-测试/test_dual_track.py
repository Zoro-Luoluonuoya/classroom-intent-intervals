from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from classroom_intent.asr import AsrConfig, AsrStreamSession, AudioPacket, ListPacketSource, MockTransport, StreamPacer
from classroom_intent.models import (
    ACTION_CANDIDATE,
    ACTION_NONE,
    INTENT_HAND_RAISE,
    AnalysisDecision,
    TranscriptSegment,
)
from classroom_intent.pipeline import Pipeline
from classroom_intent.store import CourseStore


class FakeClock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += max(0.0, seconds)


class StubTickets:
    def get(self) -> str:
        return "ticket"


def packet(index: int) -> AudioPacket:
    start = index * 200
    return AudioPacket(data=b"x" * 6400, start_ms=start, end_ms=start + 200)


def frame(text: str, end_ms: int, slice_type: int, index: int = 0) -> str:
    return json.dumps(
        {
            "code": 0,
            "data": {
                "voiceText": text,
                "voiceId": "v1",
                "index": index,
                "sliceType": slice_type,
                "startTime": 0,
                "endTime": end_ms,
                "finalFlag": 0,
            },
        },
        ensure_ascii=False,
    )


class DualTrackAsrTests(unittest.TestCase):
    def test_partial_and_final_share_segment_id(self) -> None:
        clock = FakeClock()
        transport = MockTransport(
            replies=[
                frame("谁来回答", 1200, 1),
                frame("谁来回答一下", 1800, 2),
                json.dumps({"type": "end"}),
            ]
        )
        session = AsrStreamSession(
            course_id="c1",
            config=AsrConfig(
                ws_url="ws://example/asr",
                model_type="m",
                voice_format="PCM",
                speed=3.0,
            ),
            tickets=StubTickets(),
            transport_factory=lambda _ticket, _config: transport,
            packets=ListPacketSource([packet(i) for i in range(10)]),
            pacer=StreamPacer(3.0, 3000, clock, clock.sleep),
            clock=clock,
            sleep=clock.sleep,
        )
        segments = list(session.run())
        self.assertEqual([item.stable for item in segments], [False, True])
        self.assertEqual(segments[0].segment_id, segments[1].segment_id)
        self.assertEqual(segments[0].text, "谁来回答")
        self.assertEqual(segments[1].text, "谁来回答一下")

    def test_partial_is_throttled_until_interval_or_question_mark(self) -> None:
        clock = FakeClock()
        transport = MockTransport(
            replies=[
                frame("谁来", 800, 1),
                frame("谁来回答", 1200, 1),
                frame("谁来回答一下", 1600, 1),
                frame("谁来回答一下？", 2000, 1),
                frame("谁来回答一下？", 2400, 2),
                json.dumps({"type": "end"}),
            ]
        )
        session = AsrStreamSession(
            course_id="c1",
            config=AsrConfig(
                ws_url="ws://example/asr",
                model_type="m",
                voice_format="PCM",
                speed=3.0,
                partial_interval_ms=1000,
                partial_min_chars=3,
            ),
            tickets=StubTickets(),
            transport_factory=lambda _ticket, _config: transport,
            packets=ListPacketSource([packet(i) for i in range(10)]),
            pacer=StreamPacer(3.0, 3000, clock, clock.sleep),
            clock=clock,
            sleep=clock.sleep,
        )
        texts = [item.text for item in session.run()]
        self.assertEqual(
            texts,
            ["谁来回答", "谁来回答一下？", "谁来回答一下？"],
        )


class _ListAsr:
    connection_count = 1

    def __init__(self, segments) -> None:
        self._segments = list(segments)

    def iter_segments(self):
        return iter(self._segments)


class _MappingAnalyzer:
    def __init__(self, decisions) -> None:
        self._decisions = decisions

    def analyze(self, segment, history):
        return self._decisions[(segment.text, segment.stable)]


def segment(text: str, end_ms: int, stable: bool, start_ms: int = 0) -> TranscriptSegment:
    return TranscriptSegment(
        course_id="course_dual",
        voice_id="v1",
        index=0,
        start_ms=start_ms,
        end_ms=end_ms,
        text=text,
        stable=stable,
    )


class RevisionPipelineTests(unittest.TestCase):
    def _run(self, segments, decisions):
        root = tempfile.mkdtemp()
        store = CourseStore(Path(root), "course_dual")
        try:
            result = Pipeline(store=store).run_stream(
                course_id="course_dual",
                asr=_ListAsr(segments),
                analyzer=_MappingAnalyzer(decisions),
                source_path="audio.mp4",
                source_sha256="sha",
                audio_duration_ms=10_000,
            )
            events = store.list_events()
            revisions = store.revisions_path.read_text(encoding="utf-8")
            manifest = store.load_manifest()
        finally:
            store.close()
        return result, events, revisions, manifest

    def test_final_revision_updates_evidence_and_keeps_one_event(self) -> None:
        result, events, _, manifest = self._run(
            [
                segment("请会的同学举手", 1200, False),
                segment("请会的同学举手回答", 1800, True, start_ms=500),
            ],
            {
                ("请会的同学举手", False): AnalysisDecision(
                    action=ACTION_CANDIDATE,
                    intent_types=(INTENT_HAND_RAISE,),
                    confidence=0.6,
                ),
                ("请会的同学举手回答", True): AnalysisDecision(
                    action=ACTION_CANDIDATE,
                    intent_types=(INTENT_HAND_RAISE,),
                    confidence=0.9,
                ),
            },
        )
        self.assertEqual(result.revised_segments, 1)
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0].intent_types, [INTENT_HAND_RAISE])
        self.assertEqual(events[0].evidence[0].text, "请会的同学举手回答")
        self.assertEqual(events[0].start_ms, 500)
        self.assertEqual(events[0].evidence[0].start_ms, 500)
        self.assertEqual(events[0].evidence[0].end_ms, 1800)
        self.assertGreaterEqual(events[0].revision, 3)
        assert manifest is not None
        self.assertEqual(manifest["revised_segments"], 1)

    def test_final_can_retract_provisional_false_positive(self) -> None:
        result, events, revisions, manifest = self._run(
            [segment("大家安静一下", 1000, False), segment("大家安静一下", 1400, True)],
            {
                ("大家安静一下", False): AnalysisDecision(
                    action=ACTION_CANDIDATE,
                    intent_types=(INTENT_HAND_RAISE,),
                    confidence=0.55,
                ),
                ("大家安静一下", True): AnalysisDecision(action=ACTION_NONE),
            },
        )
        self.assertEqual(result.revised_segments, 1)
        self.assertEqual(events, [])
        self.assertIn('"retracted": true', revisions)
        assert manifest is not None
        self.assertEqual(manifest["event_count"], 0)
