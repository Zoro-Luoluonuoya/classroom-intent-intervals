from __future__ import annotations

import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from classroom_intent.adapters import load_fake_fixture
from classroom_intent.cli import EXIT_NO_MATCH, EXIT_OK, main
from classroom_intent.fsm import EventStateMachine
from classroom_intent.models import (
    ACTION_CANDIDATE,
    ACTION_NONE,
    AnalysisDecision,
    Event,
    Evidence,
    RunConfig,
    TranscriptSegment,
)
from classroom_intent.pipeline import Pipeline
from classroom_intent.store import CourseStore


FIXTURE_PATH = Path(__file__).parent / "fixtures" / "demo_course.json"


def make_store(root: str, course_id: str = "course_demo") -> CourseStore:
    return CourseStore(Path(root), course_id)


class SkeletonPipelineTests(unittest.TestCase):
    def test_demo_pipeline_merges_closes_and_deduplicates(self) -> None:
        with tempfile.TemporaryDirectory() as root:
            fixture = load_fake_fixture(FIXTURE_PATH)
            emitted = []
            store = make_store(root)
            try:
                pipeline = Pipeline(
                    store=store,
                    config=RunConfig(),
                    emit=lambda kind, event: emitted.append((kind, event.to_dict())),
                )
                result = pipeline.run_fixture(fixture)

                self.assertEqual(result.status, "completed")
                self.assertEqual(result.event_count, 3)
                self.assertEqual(result.processed_new_segments, 11)

                events = store.list_events()
                self.assertEqual(len(events), 3)
                by_type = {event.intent_type: event for event in events}

                hand = by_type["invite_hand_raise"]
                self.assertEqual(hand.status, "closed_completed")
                self.assertEqual(hand.start_ms, 3000)
                self.assertEqual(hand.end_ms, 9800)
                self.assertEqual(len(hand.evidence), 2)
                self.assertEqual(hand.revision, 3)

                unspecified = by_type["invite_answer_unspecified"]
                self.assertEqual(unspecified.status, "closed_superseded")
                self.assertEqual(unspecified.end_ms, 22000)

                stand = by_type["invite_stand_answer"]
                self.assertEqual(stand.status, "closed_course_end")
                self.assertEqual(stand.end_ms, 30000)

                self.assertEqual(
                    [kind for kind, _payload in emitted].count("event_open"), 3
                )
                self.assertEqual(
                    [kind for kind, _payload in emitted].count("event_closed"), 3
                )

                manifest = store.load_manifest()
                self.assertIsNotNone(manifest)
                assert manifest is not None
                self.assertEqual(manifest["status"], "completed")
                self.assertEqual(manifest["tail_unprocessed_ms"], 0)
                self.assertEqual(manifest["last_processed_audio_ms"], 30000)
                self.assertEqual(manifest["event_count"], 3)

                segments_lines = (
                    store.segments_path.read_text(encoding="utf-8").splitlines()
                )
                self.assertEqual(len(segments_lines), 11)
                self.assertEqual(store.count_revisions(), 9)
            finally:
                store.close()

    def test_second_run_is_idempotent(self) -> None:
        with tempfile.TemporaryDirectory() as root:
            fixture = load_fake_fixture(FIXTURE_PATH)
            store = make_store(root)
            try:
                first = Pipeline(store=store).run_fixture(fixture)
                first_ids = [event.event_id for event in store.list_events()]
                first_revisions = store.count_revisions()
                second = Pipeline(store=store).run_fixture(fixture)
            finally:
                store.close()

            self.assertEqual(first.event_count, 3)
            self.assertEqual(second.processed_new_segments, 0)
            self.assertEqual(second.event_count, 3)

            store = make_store(root)
            try:
                second_ids = [event.event_id for event in store.list_events()]
                self.assertEqual(first_ids, second_ids)
                self.assertEqual(store.count_revisions(), first_revisions)
            finally:
                store.close()

    def test_partial_run_resumes_without_losing_open_event(self) -> None:
        with tempfile.TemporaryDirectory() as root:
            fixture = load_fake_fixture(FIXTURE_PATH)
            store = make_store(root)
            try:
                partial = Pipeline(store=store).run_fixture(
                    fixture, max_new_segments=2
                )
                self.assertEqual(partial.status, "partial")
                self.assertEqual(len(store.list_events()), 1)
                self.assertEqual(store.list_events()[0].status, "open")
            finally:
                store.close()

            resumed_store = make_store(root)
            try:
                resumed = Pipeline(store=resumed_store).run_fixture(fixture)
                events = resumed_store.list_events()
                hand = next(
                    event
                    for event in events
                    if event.intent_type == "invite_hand_raise"
                )
                manifest = resumed_store.load_manifest()
                checkpoint = json.loads(
                    resumed_store.checkpoint_path.read_text(encoding="utf-8")
                )
            finally:
                resumed_store.close()

            self.assertEqual(resumed.status, "completed")
            self.assertEqual(resumed.processed_new_segments, 9)
            self.assertEqual(len(events), 3)
            self.assertEqual(hand.status, "closed_completed")
            self.assertEqual(len(hand.evidence), 2)
            assert manifest is not None
            self.assertEqual(manifest["status"], "completed")
            self.assertEqual(checkpoint["last_processed_audio_ms"], 30000)
            self.assertIsNone(checkpoint["active_event_id"])

    def test_segment_persisted_before_analysis_is_reprocessed(self) -> None:
        with tempfile.TemporaryDirectory() as root:
            fixture = load_fake_fixture(FIXTURE_PATH)
            first_segment = fixture.segments[0]
            store = make_store(root)
            try:
                inserted = store.ingest_segment(first_segment)
                self.assertTrue(inserted)
                self.assertFalse(store.is_processed(first_segment.segment_id))
                result = Pipeline(store=store).run_fixture(fixture)
                manifest = store.load_manifest()
            finally:
                store.close()

            self.assertEqual(result.status, "completed")
            self.assertEqual(result.processed_new_segments, 11)
            self.assertEqual(result.event_count, 3)
            assert manifest is not None
            self.assertEqual(manifest["event_count"], 3)


class StateMachineTests(unittest.TestCase):
    def test_no_response_timeout_then_superseded_then_course_end(self) -> None:
        with tempfile.TemporaryDirectory() as root:
            store = make_store(root)
            config = RunConfig(merge_gap_ms=1000, no_response_timeout_ms=5000)
            fsm = EventStateMachine(store=store, config=config)
            try:
                first = TranscriptSegment(
                    course_id="course_demo",
                    voice_id="voice",
                    index=0,
                    start_ms=1000,
                    end_ms=2000,
                    text="会的同学请举手回答",
                )
                fsm.handle_segment(
                    first,
                    AnalysisDecision(
                        action=ACTION_CANDIDATE,
                        intent_type="invite_hand_raise",
                        confidence=0.9,
                    ),
                )

                quiet = TranscriptSegment(
                    course_id="course_demo",
                    voice_id="voice",
                    index=1,
                    start_ms=8000,
                    end_ms=8500,
                    text="大家安静一下",
                )
                fsm.handle_segment(quiet, AnalysisDecision(action=ACTION_NONE))
                first_event = store.list_events()[0]
                self.assertEqual(first_event.status, "closed_no_response")
                self.assertEqual(first_event.end_ms, 7000)

                second = TranscriptSegment(
                    course_id="course_demo",
                    voice_id="voice",
                    index=2,
                    start_ms=9000,
                    end_ms=9500,
                    text="谁来说说",
                )
                fsm.handle_segment(
                    second,
                    AnalysisDecision(
                        action=ACTION_CANDIDATE,
                        intent_type="invite_answer_unspecified",
                        confidence=0.8,
                    ),
                )

                third = TranscriptSegment(
                    course_id="course_demo",
                    voice_id="voice",
                    index=3,
                    start_ms=10000,
                    end_ms=10500,
                    text="请起立回答",
                )
                fsm.handle_segment(
                    third,
                    AnalysisDecision(
                        action=ACTION_CANDIDATE,
                        intent_type="invite_stand_answer",
                        confidence=0.95,
                    ),
                )
                fsm.end_course(12000)

                events = store.list_events()
            finally:
                store.close()

            self.assertEqual(len(events), 3)
            self.assertEqual(events[0].status, "closed_no_response")
            self.assertEqual(events[1].status, "closed_superseded")
            self.assertEqual(events[2].status, "closed_course_end")
            self.assertEqual(events[2].end_ms, 12000)

    def test_course_stores_are_isolated(self) -> None:
        with tempfile.TemporaryDirectory() as root:
            store_a = CourseStore(Path(root), "course_a")
            store_b = CourseStore(Path(root), "course_b")
            try:
                store_a.save_event(
                    Event(
                        event_id="evt_a",
                        course_id="course_a",
                        intent_types=["invite_hand_raise"],
                        start_ms=1000,
                        end_ms=2000,
                        status="closed_completed",
                        evidence=[
                            Evidence(
                                segment_id="course_a:v:0",
                                start_ms=1000,
                                end_ms=2000,
                                text="请举手",
                            )
                        ],
                    )
                )
                self.assertEqual(store_a.count_events(), 1)
                self.assertEqual(store_b.count_events(), 0)
                self.assertNotEqual(store_a.course_dir, store_b.course_dir)
            finally:
                store_a.close()
                store_b.close()

    def test_compound_instruction_merges_into_one_multilabel_event(self) -> None:
        with tempfile.TemporaryDirectory() as root:
            store = make_store(root)
            fsm = EventStateMachine(
                store=store, config=RunConfig(merge_gap_ms=5000)
            )
            try:
                first = TranscriptSegment(
                    course_id="course_demo",
                    voice_id="voice",
                    index=0,
                    start_ms=1000,
                    end_ms=2000,
                    text="请起立",
                )
                fsm.handle_segment(
                    first,
                    AnalysisDecision(
                        action=ACTION_CANDIDATE,
                        intent_types=("invite_stand_answer",),
                        confidence=0.8,
                    ),
                )
                second = TranscriptSegment(
                    course_id="course_demo",
                    voice_id="voice",
                    index=1,
                    start_ms=2500,
                    end_ms=3500,
                    text="并举手回答",
                )
                fsm.handle_segment(
                    second,
                    AnalysisDecision(
                        action=ACTION_CANDIDATE,
                        intent_types=(
                            "invite_stand_answer",
                            "invite_hand_raise",
                        ),
                        confidence=0.9,
                    ),
                )
                fsm.end_course(5000)
                events = store.list_events()
            finally:
                store.close()

            self.assertEqual(len(events), 1)
            event = events[0]
            self.assertEqual(
                event.intent_types,
                ["invite_stand_answer", "invite_hand_raise"],
            )
            self.assertEqual(event.intent_type, "invite_stand_answer")
            self.assertEqual(len(event.evidence), 2)
            self.assertEqual(event.revision, 3)
            self.assertEqual(event.status, "closed_course_end")
            self.assertIn("intent_types", event.to_dict())

    def test_superseded_event_uses_response_tail_not_next_question_start(self) -> None:
        with tempfile.TemporaryDirectory() as root:
            store = make_store(root)
            fsm = EventStateMachine(
                store=store,
                config=RunConfig(
                    merge_gap_ms=5000,
                    no_response_timeout_ms=30000,
                    response_tail_ms=5000,
                ),
            )
            try:
                first = TranscriptSegment(
                    course_id="course_demo",
                    voice_id="voice",
                    index=0,
                    start_ms=1000,
                    end_ms=2000,
                    text="谁来回答？",
                )
                fsm.handle_segment(
                    first,
                    AnalysisDecision(
                        action=ACTION_CANDIDATE,
                        intent_type="invite_answer_unspecified",
                        confidence=0.8,
                    ),
                )
                second = TranscriptSegment(
                    course_id="course_demo",
                    voice_id="voice",
                    index=1,
                    start_ms=20000,
                    end_ms=21000,
                    text="下一题谁来回答？",
                )
                fsm.handle_segment(
                    second,
                    AnalysisDecision(
                        action=ACTION_CANDIDATE,
                        intent_type="invite_answer_unspecified",
                        confidence=0.8,
                    ),
                )
                events = store.list_events()
            finally:
                store.close()

            self.assertEqual(len(events), 2)
            self.assertEqual(events[0].end_ms, 7000)
            self.assertEqual(events[1].start_ms, 20000)

    def test_explicit_new_question_splits_even_within_merge_gap(self) -> None:
        with tempfile.TemporaryDirectory() as root:
            store = make_store(root)
            fsm = EventStateMachine(store=store, config=RunConfig(merge_gap_ms=5000))
            try:
                first = TranscriptSegment(
                    course_id="course_demo",
                    voice_id="voice",
                    index=0,
                    start_ms=1000,
                    end_ms=2000,
                    text="谁来回答？",
                )
                fsm.handle_segment(
                    first,
                    AnalysisDecision(
                        action=ACTION_CANDIDATE,
                        intent_type="invite_answer_unspecified",
                        confidence=0.8,
                    ),
                )
                second = TranscriptSegment(
                    course_id="course_demo",
                    voice_id="voice",
                    index=1,
                    start_ms=3000,
                    end_ms=4000,
                    text="下一题谁来回答？",
                )
                fsm.handle_segment(
                    second,
                    AnalysisDecision(
                        action=ACTION_CANDIDATE,
                        intent_type="invite_answer_unspecified",
                        confidence=0.8,
                    ),
                )
                events = store.list_events()
            finally:
                store.close()

            self.assertEqual(len(events), 2)
            self.assertEqual(events[0].end_ms, 3000)
            self.assertEqual(events[1].start_ms, 3000)


class LookupCliTests(unittest.TestCase):
    def test_lookup_by_point_and_range(self) -> None:
        with tempfile.TemporaryDirectory() as root:
            buffer = io.StringIO()
            with redirect_stdout(buffer):
                code = main(
                    [
                        "run",
                        "--fixture",
                        str(FIXTURE_PATH),
                        "--run-root",
                        root,
                        "--quiet",
                    ]
                )
            self.assertEqual(code, EXIT_OK)

            buffer = io.StringIO()
            with redirect_stdout(buffer):
                code = main(
                    [
                        "lookup",
                        "--course",
                        "course_demo",
                        "--run-root",
                        root,
                        "--at-ms",
                        "5000",
                    ]
                )
            self.assertEqual(code, EXIT_OK)
            payload = json.loads(buffer.getvalue().strip())
            self.assertEqual(payload["intent_type"], "invite_hand_raise")

            buffer = io.StringIO()
            with redirect_stdout(buffer):
                code = main(
                    [
                        "lookup",
                        "--course",
                        "course_demo",
                        "--run-root",
                        root,
                        "--range",
                        "14000-18000",
                    ]
                )
            self.assertEqual(code, EXIT_OK)
            payload = json.loads(buffer.getvalue().strip())
            self.assertEqual(payload["intent_type"], "invite_answer_unspecified")

            buffer = io.StringIO()
            with redirect_stdout(buffer):
                code = main(
                    [
                        "lookup",
                        "--course",
                        "course_demo",
                        "--run-root",
                        root,
                        "--at-ms",
                        "11000",
                    ]
                )
            self.assertEqual(code, EXIT_NO_MATCH)
            payload = json.loads(buffer.getvalue().strip())
            self.assertEqual(payload["events"], [])


if __name__ == "__main__":
    unittest.main()
