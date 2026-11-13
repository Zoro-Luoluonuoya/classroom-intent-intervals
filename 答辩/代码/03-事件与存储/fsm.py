from __future__ import annotations

from typing import Callable, Optional

from .addressing import (
    is_individual_name_only,
    mentions_named_response,
    replace_unspecified_with_stand,
)
from .boundaries import (
    continues_same_interaction,
    event_start_ms,
    starts_new_interaction,
    starts_new_question_round,
)
from .closings import closing_cue_position, is_course_closing
from .postfilter import is_content_check_question, is_task_instruction
from .models import (
    ACTION_CANDIDATE,
    ACTION_CLOSE,
    ACTION_NONE,
    CLOSE_REASON_TO_STATUS,
    Event,
    Evidence,
    INTENT_ANSWER_UNSPECIFIED,
    INTENT_STAND_ANSWER,
    RunConfig,
    TranscriptSegment,
    AnalysisDecision,
    make_event_id,
    utc_now,
)
from .postfilter import is_feedback_lead
from .store import CourseStore


EventEmitter = Callable[[str, Event], None]


class EventStateMachine:
    def __init__(
        self,
        store: CourseStore,
        config: Optional[RunConfig] = None,
        emit: Optional[EventEmitter] = None,
    ) -> None:
        self.store = store
        self.config = config or RunConfig()
        self.emit = emit or (lambda _event_type, _event: None)
        self._pending_addressee: Optional[TranscriptSegment] = None

    def _notify(self, event_type: str, event: Event) -> None:
        self.emit(event_type, event)

    def _superseded_end_ms(self, active: Event, next_start_ms: int) -> int:
        """下一问开始时，把上一事件收在应答尾窗内，而不是下一问起点。"""
        return min(
            int(next_start_ms),
            active.last_evidence_end_ms + self.config.response_tail_ms,
        )

    def _new_event(self, segment: TranscriptSegment, decision: AnalysisDecision) -> Event:
        assert decision.intent_types
        start_ms = event_start_ms(segment)
        intent_types = list(decision.intent_types)
        evidence = [self._evidence(segment, decision)]
        pending = self._pending_addressee
        if (
            pending is not None
            and 0 <= segment.start_ms - pending.end_ms <= self.config.name_lead_ms
        ):
            start_ms = pending.start_ms
            evidence.insert(0, self._evidence(pending))
            intent_types = list(replace_unspecified_with_stand(intent_types))
        self._pending_addressee = None
        event = Event(
            event_id=make_event_id(
                segment.course_id,
                intent_types,
                start_ms,
                segment.text,
            ),
            course_id=segment.course_id,
            intent_types=intent_types,
            start_ms=start_ms,
            end_ms=None,
            status="open",
            evidence=evidence,
            confidence=decision.confidence,
            revision=1,
            model_version=self.config.model_version,
            prompt_version=self.config.prompt_version,
        )
        self.store.save_event(event)
        self.store.set_active_event_id(event.event_id)
        self._notify("event_open", event)
        return event

    @staticmethod
    def _evidence(
        segment: TranscriptSegment, decision: Optional[AnalysisDecision] = None
    ) -> Evidence:
        return Evidence(
            segment_id=segment.segment_id,
            start_ms=segment.start_ms,
            end_ms=segment.end_ms,
            text=segment.text,
            intent_types=tuple(decision.intent_types) if decision else (),
        )

    def _merge_event(
        self, event: Event, segment: TranscriptSegment, decision: AnalysisDecision
    ) -> Event:
        if any(item.segment_id == segment.segment_id for item in event.evidence):
            return event
        merged_types = list(event.intent_types)
        for intent_type in decision.intent_types:
            if intent_type not in merged_types:
                merged_types.append(intent_type)
        if merged_types != event.intent_types:
            event.intent_types = merged_types
        event.evidence.append(self._evidence(segment, decision))
        event.evidence.sort(key=lambda item: (item.start_ms, item.end_ms))
        event.confidence = max(event.confidence, decision.confidence)
        event.revision += 1
        event.updated_at = utc_now()
        self.store.save_event(event)
        self._notify("event_update", event)
        return event

    def _apply_addressee_policy(self, event: Event, segment: TranscriptSegment) -> Event:
        """教师随后单独点名时，把当前开放事件从“未指定”改为“站立”。"""
        mapped = replace_unspecified_with_stand(event.intent_types)
        if mapped == tuple(event.intent_types):
            return event
        event.intent_types = list(mapped)
        if not any(item.segment_id == segment.segment_id for item in event.evidence):
            event.evidence.append(
                Evidence(
                    segment_id=segment.segment_id,
                    start_ms=segment.start_ms,
                    end_ms=segment.end_ms,
                    text=segment.text,
                    intent_types=(INTENT_STAND_ANSWER,),
                )
            )
            event.evidence.sort(key=lambda item: (item.start_ms, item.end_ms))
        event.revision += 1
        event.updated_at = utc_now()
        self.store.save_event(event)
        self._notify("event_update", event)
        return event

    def _merge_named_response(
        self, event: Event, segment: TranscriptSegment, decision: AnalysisDecision
    ) -> Event:
        """教师点名某个学生读/说时，把上一问并入并升级为站立作答。"""
        event = self._merge_event(event, segment, decision)
        if INTENT_ANSWER_UNSPECIFIED not in event.intent_types:
            return event
        event.intent_types = [
            intent_type
            for intent_type in event.intent_types
            if intent_type != INTENT_ANSWER_UNSPECIFIED
        ]
        if INTENT_STAND_ANSWER not in event.intent_types:
            event.intent_types.append(INTENT_STAND_ANSWER)
        event.revision += 1
        event.updated_at = utc_now()
        self.store.save_event(event)
        self._notify("event_update", event)
        return event

    def handle_segment(
        self, segment: TranscriptSegment, decision: AnalysisDecision
    ) -> Optional[Event]:
        active = self.store.get_active_event()

        if (
            active is not None
            and decision.action != ACTION_CANDIDATE
            and segment.start_ms - active.last_evidence_end_ms
            > self.config.no_response_timeout_ms
        ):
            self.close_active(
                "no_response",
                active.last_evidence_end_ms + self.config.response_tail_ms,
            )
            active = None

        if decision.action == ACTION_CLOSE:
            assert decision.close_reason is not None
            close_at = (
                decision.close_at_ms
                if decision.close_at_ms is not None
                else segment.start_ms
            )
            return self.close_active(decision.close_reason, close_at)

        if active is not None and is_course_closing(segment.text):
            return self.close_active(
                "response_completed",
                max(segment.start_ms, active.last_evidence_end_ms),
            )

        if active is not None and is_task_instruction(segment.text):
            return self.close_active(
                "response_completed",
                max(
                    active.start_ms,
                    min(
                        segment.start_ms,
                        active.last_evidence_end_ms + self.config.response_tail_ms,
                    ),
                ),
            )

        if active is not None and closing_cue_position(segment.text) is not None:
            return self._handle_closing_segment(active, segment, decision)

        feedback_closed = None
        if (
            active is not None
            and is_feedback_lead(segment.text)
            and segment.start_ms > active.last_evidence_end_ms
        ):
            feedback_closed = self.close_active("response_completed", segment.start_ms)
            active = None

        if decision.action != ACTION_CANDIDATE:
            if is_individual_name_only(segment.text):
                if active is not None:
                    if (
                        segment.start_ms - active.last_evidence_end_ms
                        <= self.config.merge_gap_ms
                    ):
                        return self._apply_addressee_policy(active, segment)
                    self.close_active(
                        "superseded",
                        self._superseded_end_ms(active, segment.start_ms),
                    )
                    active = None
                self._pending_addressee = segment
            return feedback_closed if feedback_closed is not None else active

        assert decision.intent_types
        if (
            active is not None
            and INTENT_STAND_ANSWER in decision.intent_types
            and INTENT_ANSWER_UNSPECIFIED in active.intent_types
            and mentions_named_response(segment.text)
            and segment.start_ms - active.last_evidence_end_ms
            <= self.config.relay_window_ms
        ):
            return self._merge_named_response(active, segment, decision)
        shares_intent = active is not None and bool(
            set(active.intent_types) & set(decision.intent_types)
        )
        if active is not None and shares_intent:
            within_merge_window = (
                segment.start_ms - active.last_evidence_end_ms
                <= self.config.merge_gap_ms
            )
            relay = (
                continues_same_interaction(segment.text)
                and segment.start_ms - active.last_evidence_end_ms
                <= self.config.relay_window_ms
            )
            starts_new_round = starts_new_interaction(
                segment.text
            ) or starts_new_question_round(segment.text)
            if (
                not starts_new_round
                and active.last_evidence_end_ms - active.start_ms >= 30_000
                and is_content_check_question(segment.text)
            ):
                starts_new_round = True
            if (within_merge_window or relay) and not starts_new_round:
                return self._merge_event(active, segment, decision)
            self.close_active(
                "superseded", self._superseded_end_ms(active, event_start_ms(segment))
            )
            active = None

        if active is not None:
            self.close_active(
                "superseded", self._superseded_end_ms(active, event_start_ms(segment))
            )
            active = None

        deterministic_id = make_event_id(
            segment.course_id,
            decision.intent_types,
            segment.start_ms,
            segment.text,
        )
        existing = self.store.get_event(deterministic_id)
        if existing is not None:
            self.store.set_active_event_id(existing.event_id)
            return self._merge_event(existing, segment, decision)
        return self._new_event(segment, decision)

    def _handle_closing_segment(
        self, active: Event, segment: TranscriptSegment, decision: AnalysisDecision
    ) -> Event:
        """教师明确收尾时闭合开放事件。

        - 多学生接力：本片段仍属于同一问题，先并入再闭合；
        - 其余候选片段：这是上一轮的收尾反馈，不另开新事件；
        - 非候选片段：直接闭合。
        """
        if decision.action == ACTION_CANDIDATE:
            relay = (
                continues_same_interaction(segment.text)
                and not starts_new_interaction(segment.text)
                and segment.start_ms - active.last_evidence_end_ms
                <= self.config.relay_window_ms
            )
            if relay:
                self._merge_event(active, segment, decision)
        return self.close_active("response_completed", segment.end_ms)

    def revise_segment(
        self, segment: TranscriptSegment, decision: AnalysisDecision
    ) -> Optional[Event]:
        """用同一片段的终稿覆盖候选结论。

        ASR 的 sliceType=1 是候选，sliceType=2 是终稿；两者共享 segment_id。
        终稿可能改文本、改意图，也可能证明候选是误报。候选事件只保留在
        修订历史里，不进入最终事件流。
        """
        event_id = self.store.find_event_by_segment(segment.segment_id)
        if event_id is None:
            return self.handle_segment(segment, decision)
        event = self.store.get_event(event_id)
        if event is None:
            return self.handle_segment(segment, decision)

        previous_types = list(event.intent_types)

        if decision.action == ACTION_CLOSE:
            assert decision.close_reason is not None
            close_at = (
                decision.close_at_ms
                if decision.close_at_ms is not None
                else segment.start_ms
            )
            return self.close_active(decision.close_reason, close_at)

        evidence = [
            item for item in event.evidence if item.segment_id != segment.segment_id
        ]
        evidence.append(self._evidence(segment, decision))
        evidence.sort(key=lambda item: (item.start_ms, item.end_ms))
        event.evidence = evidence

        merged_types = []
        for item in evidence:
            for intent_type in item.intent_types:
                if intent_type not in merged_types:
                    merged_types.append(intent_type)
        if not merged_types:
            return self._retract_event(event)

        if self._should_detach_stable_revision(event, segment, decision, evidence):
            return self._detach_stable_revision(event, segment, decision, evidence)

        event.intent_types = merged_types
        first_evidence = min(evidence, key=lambda item: (item.start_ms, item.end_ms))
        event.start_ms = event_start_ms(first_evidence)
        if decision.action == ACTION_CANDIDATE:
            event.confidence = decision.confidence
        elif decision.action == ACTION_NONE:
            event.confidence = min(event.confidence, 0.5)
        event.revision += 1
        event.updated_at = utc_now()
        self.store.save_event(event)

        if event.intent_types != previous_types:
            self._notify("event_update", event)
        return event

    def _should_detach_stable_revision(
        self,
        event: Event,
        segment: TranscriptSegment,
        decision: AnalysisDecision,
        evidence: list[Evidence],
    ) -> bool:
        """终稿不再与已并入的旧证据共享意图时，允许拆回独立事件。

        实时路径会先用候选（sliceType=1）片段建事件；候选文本不完整时，
        模型可能把“新问题”误判成上一问的追问并并入。终稿到达后若意图与
        旧证据完全不相交，且新问题起点晚于旧证据终点，就应重走“另起事件”
        的边界判断，而不是让错误合并在终稿阶段固化。
        """
        if not segment.stable or decision.action != ACTION_CANDIDATE:
            return False
        if not decision.intent_types:
            return False
        others = [
            item for item in evidence if item.segment_id != segment.segment_id
        ]
        if not others:
            return False
        active = self.store.get_active_event()
        if active is None or active.event_id != event.event_id:
            return False
        own_types = set(decision.intent_types)
        if any(own_types & set(item.intent_types) for item in others):
            return False
        return event_start_ms(segment) > max(item.end_ms for item in others)

    def _detach_stable_revision(
        self,
        event: Event,
        segment: TranscriptSegment,
        decision: AnalysisDecision,
        evidence: list[Evidence],
    ) -> Optional[Event]:
        others = [
            item for item in evidence if item.segment_id != segment.segment_id
        ]
        self.store.delete_event_evidence(event.event_id, segment.segment_id)
        event.evidence = sorted(others, key=lambda item: (item.start_ms, item.end_ms))
        merged_types = []
        for item in event.evidence:
            for intent_type in item.intent_types:
                if intent_type not in merged_types:
                    merged_types.append(intent_type)
        if not merged_types:
            return self._retract_event(event)
        event.intent_types = merged_types
        event.start_ms = event_start_ms(event.evidence[0])
        event.revision += 1
        event.updated_at = utc_now()
        self.store.save_event(event)
        self.close_active(
            "superseded", self._superseded_end_ms(event, event_start_ms(segment))
        )
        return self.handle_segment(segment, decision)

    def _retract_event(self, event: Event) -> None:
        payload = event.to_dict()
        payload["status"] = "retracted"
        payload["retracted"] = True
        payload["revision"] = event.revision + 1
        payload["updated_at"] = utc_now()
        self.store.retract_event(event, payload)
        event.status = "retracted"
        event.revision += 1
        event.updated_at = payload["updated_at"]
        self._notify("event_retracted", event)

    def close_active(self, reason: str, end_ms: int) -> Optional[Event]:
        if reason not in CLOSE_REASON_TO_STATUS:
            raise ValueError(f"未知结束原因: {reason}")
        active = self.store.get_active_event()
        if active is None:
            return None
        safe_end = max(int(end_ms), active.last_evidence_end_ms, active.start_ms)
        active.end_ms = safe_end
        active.status = CLOSE_REASON_TO_STATUS[reason]
        active.revision += 1
        active.updated_at = utc_now()
        self.store.save_event(active)
        self.store.set_active_event_id(None)
        self._notify("event_closed", active)
        return active

    def end_course(self, audio_duration_ms: int) -> Optional[Event]:
        event = self.close_active("course_end", audio_duration_ms)
        self.store.write_checkpoint(status="completed")
        return event
