"""WS 握手 query 的参数命名测试。

依据 `docs/需求原始材料/ASR接口摘要-2025-05-26.md`：握手 query 一律 snake_case。
这条测试的作用是防止有人“顺手改成 camelCase”——请求是 snake_case，响应才是 camelCase，
两者混用会让握手失败，而失败信息不会告诉你哪个字段错了。
"""

from __future__ import annotations

import unittest
from urllib.parse import parse_qsl, urlsplit

from classroom_intent.adapters import build_ws_url
from classroom_intent.asr import AsrConfig

BASE = "wss://ai-open-dev.test.seewo.com/websocket/v1/asr"


def config(**overrides) -> AsrConfig:
    params = {
        "ws_url": BASE,
        "model_type": "TENCENT_SPEECH_RECOGNITION",
        "engine_model_type": "COMMON_CHINESE_16K",
        "voice_format": "AAC",
        "sample_rate": 16_000,
    }
    params.update(overrides)
    return AsrConfig(**params)


def query_of(url: str) -> dict[str, str]:
    return dict(parse_qsl(urlsplit(url).query, keep_blank_values=True))


class WsUrlTest(unittest.TestCase):
    def test_query_keys_are_snake_case(self):
        params = query_of(build_ws_url(config(), "T-1", "aid", "uid"))
        self.assertEqual(
            set(params),
            {
                "ticket",
                "app_id",
                "user_id",
                "model_type",
                "engine_model_type",
                "voice_format",
                "sample_rate",
            },
        )
        for camel in ("appId", "userId", "modelType", "engineModelType", "voiceFormat", "sampleRate"):
            self.assertNotIn(camel, params, f"{camel} 是响应字段风格，不能出现在握手 query 里")

    def test_values_are_passed_through(self):
        params = query_of(build_ws_url(config(), "T-1", "aid", "uid"))
        self.assertEqual(params["ticket"], "T-1")
        self.assertEqual(params["app_id"], "aid")
        self.assertEqual(params["user_id"], "uid")
        self.assertEqual(params["model_type"], "TENCENT_SPEECH_RECOGNITION")
        self.assertEqual(params["engine_model_type"], "COMMON_CHINESE_16K")
        self.assertEqual(params["voice_format"], "AAC")
        self.assertEqual(params["sample_rate"], "16000")

    def test_empty_voice_format_is_omitted(self):
        """voice_format 是「建议」参数；留空应不发，交给服务端默认（SPEEX）。"""
        params = query_of(build_ws_url(config(voice_format=""), "T-1", "aid", "uid"))
        self.assertNotIn("voice_format", params)

    def test_existing_query_is_preserved(self):
        url = build_ws_url(config(ws_url=BASE + "?from=test"), "T-1", "aid", "uid")
        params = query_of(url)
        self.assertEqual(params["from"], "test")
        self.assertEqual(params["ticket"], "T-1")

    def test_path_and_scheme_untouched(self):
        parts = urlsplit(build_ws_url(config(), "T-1", "aid", "uid"))
        self.assertEqual(parts.scheme, "wss")
        self.assertEqual(parts.netloc, "ai-open-dev.test.seewo.com")
        self.assertEqual(parts.path, "/websocket/v1/asr")


if __name__ == "__main__":
    unittest.main()
