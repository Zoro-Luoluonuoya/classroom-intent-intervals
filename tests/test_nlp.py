from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from classroom_intent.models import (
    ACTION_CANDIDATE,
    ACTION_NONE,
    INTENT_HAND_RAISE,
    TranscriptSegment,
)
from classroom_intent.nlp import (
    NlpCache,
    NlpParseError,
    NlpUsage,
    PlatformAuth,
    PlatformNlpAnalyzer,
    PlatformNlpClient,
    decision_from_payload,
    parse_decision_payload,
    strip_json_fence,
)


def response(content: str) -> bytes:
    return json.dumps(
        {
            "code": 0,
            "data": {
                "choices": [{"message": {"role": "assistant", "content": content}}],
                "usage": {"input": 12, "output": 5, "total": 17},
            },
            "errorMsg": "success",
        },
        ensure_ascii=False,
    ).encode("utf-8")


def seg(text: str, index: int = 0, start: int = 0, end: int = 1000) -> TranscriptSegment:
    return TranscriptSegment(
        course_id="c",
        voice_id="v",
        index=index,
        start_ms=start,
        end_ms=end,
        text=text,
        stable=False,
    )


class AuthTests(unittest.TestCase):
    def test_access_token_is_cached_and_uses_grant_type(self) -> None:
        now = 1_000_000.0
        calls = []

        def post(url, headers, body, timeout):
            calls.append((url, headers, body))
            return json.dumps(
                {
                    "code": 200,
                    "body": {
                        "accessToken": "token-1",
                        "expireTime": 7200,
                        "expireAt": int((now + 7200) * 1000),
                    },
                }
            ).encode()

        auth = PlatformAuth(
            app_id="aid",
            app_secret="secret",
            post=post,
            clock=lambda: now,
        )
        self.assertEqual(auth.get_token(), "token-1")
        self.assertEqual(auth.get_token(), "token-1")
        self.assertEqual(len(calls), 1)
        url, headers, body = calls[0]
        self.assertTrue(url.endswith("/api/v1/token/access"))
        self.assertEqual(headers["x-open-appId"], "aid")
        self.assertEqual(headers["x-open-grantType"], "authorization")
        self.assertEqual(body, b"")


class ClientTests(unittest.TestCase):
    def test_strips_markdown_fence(self) -> None:
        raw = '```json\n{"intent_types":["invite_hand_raise"],"confidence":0.9}\n```'
        self.assertEqual(
            strip_json_fence(raw),
            '{"intent_types":["invite_hand_raise"],"confidence":0.9}',
        )

    def test_parses_content_and_usage(self) -> None:
        class Auth:
            def get_token(self):
                return "t"

        client = PlatformNlpClient(
            base_url="https://example/nlp",
            auth=Auth(),
            app_id="aid",
            user_id="uid",
            post=lambda url, headers, body, timeout: response(
                '```json\n{"intent_types":["invite_hand_raise"],"confidence":0.93,"reason":"x"}\n```'
            ),
        )
        payload, usage = client.complete("OPENAI_GPT_35", [{"role": "user", "content": "x"}])
        self.assertEqual(payload["intent_types"], ["invite_hand_raise"])
        self.assertEqual(usage.input_tokens, 12)
        self.assertEqual(usage.output_tokens, 5)

    def test_invalid_json_raises(self) -> None:
        with self.assertRaises(NlpParseError):
            parse_decision_payload("not json")


class AnalyzerTests(unittest.TestCase):
    def _cache(self):
        root = tempfile.mkdtemp()
        return NlpCache(Path(root) / "cache.sqlite3")

    def test_rule_gate_skips_model_for_non_candidate(self) -> None:
        class Client:
            def __init__(self):
                self.calls = 0

            def complete(self, **kwargs):
                self.calls += 1
                return {"intent_types": []}, NlpUsage()

        client = Client()
        analyzer = PlatformNlpAnalyzer(client=client, cache=self._cache())
        try:
            decision = analyzer.analyze(seg("大家安静一下"), [])
        finally:
            analyzer.close()
        self.assertEqual(decision.action, ACTION_NONE)
        self.assertEqual(client.calls, 0)

    def test_empty_model_does_not_veto_strong_rule_invitation(self) -> None:
        class Client:
            def complete(self, **kwargs):
                return {"intent_types": [], "confidence": 0.0}, NlpUsage()

        analyzer = PlatformNlpAnalyzer(
            client=Client(), cache=self._cache(), refine_empty=False
        )
        text = (
            "那这样的两句话你还可以怎么说呢？比如说，第一句啊，我们小李是我和小张"
            "是我的好朋友。朱欣怡，你说说看。"
        )
        current = seg(text, start=0, end=60_000)
        try:
            decision = analyzer.analyze(current, [])
        finally:
            analyzer.close()
        self.assertEqual(decision.action, ACTION_CANDIDATE)
        self.assertEqual(decision.intent_types, ("invite_answer_unspecified",))

    def test_candidate_calls_model_once_then_cache_hits(self) -> None:
        class Client:
            def __init__(self):
                self.calls = 0
                self.messages = None

            def complete(self, model, messages, max_tokens):
                self.calls += 1
                self.messages = messages
                return (
                    {
                        "intent_types": ["invite_hand_raise"],
                        "confidence": 0.95,
                        "reason": "明确邀请举手",
                    },
                    NlpUsage(input_tokens=10, output_tokens=4),
                )

        client = Client()
        analyzer = PlatformNlpAnalyzer(client=client, cache=self._cache())
        history = [seg("同学们看这里", index=0, start=0, end=1000)]
        current = seg("会的同学请举手回答", index=1, start=1200, end=2000)
        try:
            first = analyzer.analyze(current, history)
            second = analyzer.analyze(current, history)
        finally:
            analyzer.close()
        self.assertEqual(first.action, ACTION_CANDIDATE)
        self.assertEqual(first.intent_types, (INTENT_HAND_RAISE,))
        self.assertEqual(second.action, ACTION_CANDIDATE)
        self.assertEqual(client.calls, 1)
        self.assertEqual(analyzer.stats["latch_hits"], 1)
        self.assertIn("同学们看这里", client.messages[1]["content"])

    def test_disk_cache_hits_across_analyzers(self) -> None:
        class Client:
            def __init__(self):
                self.calls = 0

            def complete(self, **kwargs):
                self.calls += 1
                return (
                    {"intent_types": ["invite_hand_raise"], "confidence": 0.9},
                    NlpUsage(),
                )

        client = Client()
        path = Path(tempfile.mkdtemp()) / "cache.sqlite3"
        history = [seg("看黑板", index=0)]
        current = seg("会的同学请举手回答", index=1, start=1200, end=2000)
        first = PlatformNlpAnalyzer(client=client, cache=NlpCache(path), model="M")
        try:
            first.analyze(current, history)
        finally:
            first.close()
        second = PlatformNlpAnalyzer(client=client, cache=NlpCache(path), model="M")
        try:
            decision = second.analyze(current, history)
        finally:
            second.close()
        self.assertEqual(decision.intent_types, (INTENT_HAND_RAISE,))
        self.assertEqual(client.calls, 1)
        self.assertEqual(second.stats["cache_hits"], 1)

    def test_model_failure_falls_back_to_rule(self) -> None:
        class Client:
            def complete(self, **kwargs):
                raise RuntimeError("platform down")

        analyzer = PlatformNlpAnalyzer(client=Client(), cache=self._cache())
        try:
            decision = analyzer.analyze(seg("会的同学请举手回答"), [])
        finally:
            analyzer.close()
        self.assertEqual(decision.action, ACTION_CANDIDATE)
        self.assertEqual(decision.intent_types, (INTENT_HAND_RAISE,))
        self.assertEqual(analyzer.stats["degraded"], 1)

    def test_primary_model_failure_uses_fallback(self) -> None:
        class Client:
            def __init__(self):
                self.models = []

            def complete(self, model, messages, max_tokens):
                self.models.append(model)
                if model == "PRIMARY":
                    raise RuntimeError("not enabled")
                return ({"intent_types": ["invite_answer_unspecified"], "confidence": 0.8}, NlpUsage())

        client = Client()
        analyzer = PlatformNlpAnalyzer(
            client=client,
            cache=self._cache(),
            model="PRIMARY",
            fallback_model="FALLBACK",
        )
        try:
            decision = analyzer.analyze(seg("谁来回答这个问题"), [])
        finally:
            analyzer.close()
        self.assertEqual(client.models, ["PRIMARY", "FALLBACK"])
        self.assertEqual(decision.intent_types, ("invite_answer_unspecified",))

    def test_empty_intent_list_is_none(self) -> None:
        self.assertEqual(decision_from_payload({"intent_types": []}).to_analysis().action, ACTION_NONE)


class GateVersionTests(unittest.TestCase):
    def _analyzer(self, gate: str, client):
        cache = NlpCache(Path(tempfile.mkdtemp()) / f"{gate}.sqlite3")
        return PlatformNlpAnalyzer(client=client, cache=cache, gate_version=gate)

    def test_v2_consults_model_on_question_without_rule_keyword(self) -> None:
        class Client:
            def __init__(self):
                self.calls = 0

            def complete(self, **kwargs):
                self.calls += 1
                return (
                    {"intent_types": ["invite_answer_unspecified"], "confidence": 0.8},
                    NlpUsage(),
                )

        client = Client()
        analyzer = self._analyzer("v2", client)
        try:
            decision = analyzer.analyze(seg("朱雨辰，请问你25×2算的是什么？"), [])
        finally:
            analyzer.close()
        self.assertEqual(client.calls, 1)
        self.assertEqual(decision.intent_types, ("invite_stand_answer",))
        self.assertEqual(analyzer.stats["gate_hits"], 1)
        self.assertEqual(analyzer.stats["addressee_mapped"], 1)

    def test_v1_keeps_model_closed_for_same_text(self) -> None:
        class Client:
            def __init__(self):
                self.calls = 0

            def complete(self, **kwargs):
                self.calls += 1
                return ({"intent_types": ["invite_answer_unspecified"]}, NlpUsage())

        client = Client()
        analyzer = self._analyzer("v1", client)
        try:
            decision = analyzer.analyze(seg("朱雨辰，请问你25×2算的是什么？"), [])
        finally:
            analyzer.close()
        self.assertEqual(client.calls, 0)
        self.assertEqual(decision.action, ACTION_NONE)


class RefineAndFilterTests(unittest.TestCase):
    def _cache(self):
        return NlpCache(Path(tempfile.mkdtemp()) / "cache.sqlite3")

    def test_post_filter_drops_ritual_short_segment(self) -> None:
        class Client:
            def complete(self, **kwargs):
                return ({"intent_types": ["invite_answer_unspecified"], "confidence": 0.9}, NlpUsage())

        analyzer = PlatformNlpAnalyzer(client=Client(), cache=self._cache(), refine_empty=False)
        segment = TranscriptSegment(
            course_id="c", voice_id="v", index=0, start_ms=0, end_ms=1000,
            text="能口算出来了吗？可以了吧？", stable=True,
        )
        try:
            decision = analyzer.analyze(segment, [])
        finally:
            analyzer.close()
        self.assertEqual(decision.action, ACTION_NONE)
        self.assertEqual(analyzer.stats["post_filtered"], 1)

    def test_refine_recovers_empty_stable_segment(self) -> None:
        class Client:
            def __init__(self):
                self.calls = 0

            def complete(self, model, messages, max_tokens):
                self.calls += 1
                system = messages[0]["content"]
                if "二遍判定器" in system:
                    return ({"intent_types": ["invite_answer_unspecified"], "confidence": 0.8}, NlpUsage())
                return ({"intent_types": [], "confidence": 0.0}, NlpUsage())

        client = Client()
        analyzer = PlatformNlpAnalyzer(client=client, cache=self._cache(), refine_empty=True)
        segment = TranscriptSegment(
            course_id="c", voice_id="v", index=0, start_ms=0, end_ms=1000,
            text="下一题下面哪些算式是正确的？", stable=True,
        )
        try:
            decision = analyzer.analyze(segment, [])
        finally:
            analyzer.close()
        self.assertEqual(decision.intent_types, ("invite_answer_unspecified",))
        self.assertEqual(analyzer.stats["refine_calls"], 1)
        self.assertEqual(client.calls, 2)
