from __future__ import annotations

import json
import tempfile
import time
import unittest
from pathlib import Path

from classroom_intent.asr import (
    AsrConfig,
    AsrReconnectError,
    AsrStreamSession,
    AudioPacket,
    ListPacketSource,
    MockTransport,
    StreamPacer,
    parse_result,
)
from classroom_intent.adapters import SeewoAsrAdapter
from classroom_intent.fsm import EventStateMachine
from classroom_intent.models import ACTION_CANDIDATE, AnalysisDecision, RunConfig, TranscriptSegment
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
    def __init__(self) -> None:
        self.calls = 0

    def get(self) -> str:
        self.calls += 1
        return f"ticket-{self.calls}"


def packet(index: int, duration_ms: int = 200) -> AudioPacket:
    start = index * duration_ms
    return AudioPacket(data=b"x" * 6400, start_ms=start, end_ms=start + duration_ms)


def stable_message(start: int, end: int, text: str, index: int = 0) -> str:
    return json.dumps(
        {
            "code": 0,
            "errorMsg": "success",
            "data": {
                "voiceText": text,
                "voiceId": "v1",
                "index": index,
                "sliceType": 2,
                "startTime": start,
                "endTime": end,
                "finalFlag": 0,
                "wordList": [
                    {"word": text, "startTime": start, "endTime": end, "stableFlag": 1}
                ],
            }
        },
        ensure_ascii=False,
    )


def unstable_message(start: int, end: int, text: str) -> str:
    return json.dumps(
        {
            "code": 0,
            "errorMsg": "success",
            "data": {
                "voiceText": text,
                "voiceId": "v1",
                "index": 0,
                "sliceType": 1,
                "startTime": start,
                "endTime": end,
                "finalFlag": 0,
                "wordList": [
                    {"word": text, "startTime": start, "endTime": end, "stableFlag": 0}
                ],
            }
        },
        ensure_ascii=False,
    )


class PacerTests(unittest.TestCase):
    def test_burst_never_exceeds_three_seconds_per_second(self) -> None:
        clock = FakeClock()
        pacer = StreamPacer(
            speed=3.0, max_burst_ms=3000, clock=clock, sleep=clock.sleep
        )
        stamps = []
        for _ in range(40):
            pacer.pace(200)
            stamps.append(clock.now)
        for i, start in enumerate(stamps):
            total = sum(200 for stamp in stamps[i:] if stamp - start < 1.0)
            self.assertLessEqual(total, 3000, f"window at {start:.3f}s exceeded cap")

    def test_send_schedule_does_not_drift_over_long_courses(self) -> None:
        clock = FakeClock()

        def sleep_with_overhead(seconds: float) -> None:
            clock.sleep(seconds + 0.002)

        pacer = StreamPacer(
            speed=1.0,
            max_burst_ms=3000,
            clock=clock,
            sleep=sleep_with_overhead,
        )
        for _ in range(1000):
            pacer.pace(200)
        # 第 1000 个包按音频时间轴应在 199.8s；每包 2ms 开销若累加会漂移 2s。
        self.assertLess(abs(clock.now - 199.8), 0.01)


class ParserTests(unittest.TestCase):
    def test_accepts_camel_case_and_string_slice_type(self) -> None:
        result = parse_result(
            {
                "data": {
                    "voiceId": "v",
                    "sliceType": "2",
                    "startTime": 100,
                    "endTime": 900,
                    "voiceText": "谁来回答",
                }
            }
        )
        assert result is not None
        self.assertTrue(result.stable)
        self.assertEqual((result.start_ms, result.end_ms), (100, 900))

    def test_unstable_is_not_stable(self) -> None:
        result = parse_result(json.loads(unstable_message(0, 500, "谁来")))
        assert result is not None
        self.assertFalse(result.stable)

    def test_response_parser_does_not_accept_query_style_names(self) -> None:
        """请求 query 是 snake_case，响应是 camelCase；解析层不能复用 query 名字。"""
        result = parse_result(
            {
                "data": {
                    "voice_text_str": "谁来回答",
                    "voice_id": "v",
                    "slice_type": 2,
                    "start_time": 0,
                    "end_time": 500,
                }
            }
        )
        self.assertIsNone(result)

    def test_non_zero_code_is_rejected(self) -> None:
        """WS 成功码是数字 0；与 ticket 的字符串 "200" 不是一回事。"""
        payload = json.loads(stable_message(0, 500, "请举手回答"))
        payload["code"] = 1001
        payload["errorMsg"] = "invalid voice_format"
        self.assertIsNone(parse_result(payload))


class SessionTests(unittest.TestCase):
    def _session(self, packets, factories, clock, end_timeout_ms=1000):
        config = AsrConfig(
            ws_url="wss://mock/asr",
            model_type="TENCENT_SPEECH_RECOGNITION",
            voice_format="aac",
            speed=3.0,
            end_timeout_ms=end_timeout_ms,
        )
        tickets = StubTickets()
        created = []

        def factory(ticket, cfg):
            transport = factories[len(created)](ticket)
            created.append(transport)
            return transport

        session = AsrStreamSession(
            course_id="course_demo",
            config=config,
            tickets=tickets,
            transport_factory=factory,
            packets=ListPacketSource(packets),
            pacer=StreamPacer(3.0, 3000, clock, clock.sleep),
            clock=clock,
            sleep=clock.sleep,
        )
        return session, tickets, created

    def test_only_stable_results_are_yielded_and_end_frame_is_sent(self) -> None:
        clock = FakeClock()
        replies = [
            unstable_message(0, 500, "谁来"),
            stable_message(600, 1400, "谁来回答一下"),
            json.dumps({"type": "end"}),
        ]
        first = MockTransport(replies=replies)
        session, _, created = self._session(
            [packet(i) for i in range(4)], [lambda _t: first], clock
        )
        segments = list(session.run())
        self.assertEqual(len(segments), 1)
        self.assertEqual(segments[0].text, "谁来回答一下")
        self.assertEqual(segments[0].start_ms, 600)
        self.assertEqual(first.sent_text, ['{"type":"end"}'])

    def test_reconnect_resumes_from_backoff_and_dedupes(self) -> None:
        clock = FakeClock()
        first = MockTransport(fail_after_sends=15)
        second = MockTransport(
            replies=[stable_message(1000, 1800, "请举手回答"), json.dumps({"type": "end"})]
        )
        queue = [lambda _t: first, lambda _t: second]
        session, tickets, _ = self._session(
            [packet(i) for i in range(20)], queue, clock
        )
        segments = list(session.run())
        self.assertEqual(tickets.calls, 2)
        self.assertEqual(len(segments), 1)
        self.assertEqual(segments[0].text, "请举手回答")
        # 第一次发送到 3000ms，回退 2500ms 后从 500ms 之后续传
        self.assertEqual(second.sent[0][:1], b"x")
        self.assertGreaterEqual(len(second.sent), 15)

    def test_reconnect_stops_after_max_attempts(self) -> None:
        clock = FakeClock()
        factories = [lambda _t: MockTransport(fail_after_sends=0) for _ in range(5)]
        session, tickets, _ = self._session([packet(0)], factories, clock)
        with self.assertRaises(AsrReconnectError):
            list(session.run())
        self.assertEqual(tickets.calls, 4)

    def test_end_timeout_does_not_hang_without_ack(self) -> None:
        clock = FakeClock()
        transport = MockTransport(replies=[])
        session, _, _ = self._session([packet(0)], [lambda _t: transport], clock)
        self.assertEqual(list(session.run()), [])
        self.assertEqual(transport.sent_text, ['{"type":"end"}'])

    def test_empty_final_frame_finishes_without_waiting_timeout(self) -> None:
        clock = FakeClock()
        terminal = json.dumps(
            {"code": 0, "data": {"voiceId": "v1", "finalFlag": 1}},
            ensure_ascii=False,
        )
        transport = MockTransport(
            replies=[stable_message(0, 600, "请举手回答"), terminal]
        )
        session, _, _ = self._session(
            [packet(i) for i in range(4)], [lambda _t: transport], clock
        )
        started = time.monotonic()
        segments = list(session.run())
        self.assertLess(time.monotonic() - started, 2.0)
        self.assertEqual(len(segments), 1)


class ForcedSplitTests(unittest.TestCase):
    def test_sixty_second_server_split_does_not_close_event(self) -> None:
        with tempfile.TemporaryDirectory() as root:
            store = CourseStore(Path(root), "course_demo")
            fsm = EventStateMachine(store=store, config=RunConfig(merge_gap_ms=5000))
            try:
                first = TranscriptSegment(
                    course_id="course_demo",
                    voice_id="v1",
                    index=0,
                    start_ms=0,
                    end_ms=60000,
                    text="请同学们思考一下这个问题然后举手回答",
                )
                second = TranscriptSegment(
                    course_id="course_demo",
                    voice_id="v1",
                    index=1,
                    start_ms=60000,
                    end_ms=66000,
                    text="想好了就举手",
                )
                decision = AnalysisDecision(
                    action=ACTION_CANDIDATE,
                    intent_type="invite_hand_raise",
                    confidence=0.9,
                )
                fsm.handle_segment(first, decision)
                fsm.handle_segment(second, decision)
                fsm.end_course(70000)
                events = store.list_events()
            finally:
                store.close()

            self.assertEqual(len(events), 1)
            self.assertEqual(len(events[0].evidence), 2)
            self.assertEqual(events[0].start_ms, 0)
            self.assertEqual(events[0].end_ms, 70000)
            self.assertEqual(events[0].status, "closed_course_end")


class MockWebSocketPipelineTests(unittest.TestCase):
    def test_mock_ws_to_events_end_to_end(self) -> None:
        clock = FakeClock()
        transport = MockTransport(
            replies=[
                stable_message(0, 600, "会的同学请举手回答"),
                json.dumps({"type": "end"}),
            ]
        )
        config = AsrConfig(
            ws_url="wss://mock/asr",
            model_type="TENCENT_SPEECH_RECOGNITION",
            voice_format="aac",
            speed=3.0,
        )
        adapter = SeewoAsrAdapter(
            course_id="course_mock",
            config=config,
            packets=ListPacketSource([packet(i) for i in range(3)]),
            ticket_provider=StubTickets(),
            transport_factory=lambda _ticket, _cfg: transport,
            pacer=StreamPacer(3.0, 3000, clock, clock.sleep),
        )

        class Analyzer:
            def analyze(self, segment, history):
                if "举手" in segment.text:
                    return AnalysisDecision(
                        action=ACTION_CANDIDATE,
                        intent_type="invite_hand_raise",
                        confidence=0.9,
                    )
                return AnalysisDecision()

        with tempfile.TemporaryDirectory() as root:
            store = CourseStore(Path(root), "course_mock")
            try:
                result = Pipeline(store=store).run_stream(
                    course_id="course_mock",
                    asr=adapter,
                    analyzer=Analyzer(),
                    source_path="mock://course",
                    source_sha256="0" * 64,
                    audio_duration_ms=600,
                )
                events = store.list_events()
                manifest = store.load_manifest()
            finally:
                store.close()

        self.assertEqual(result.status, "completed")
        self.assertEqual(result.event_count, 1)
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0].intent_types, ["invite_hand_raise"])
        self.assertEqual(events[0].status, "closed_course_end")
        self.assertEqual(transport.sent_text, ['{"type":"end"}'])
        assert manifest is not None
        self.assertEqual(manifest["event_count"], 1)
