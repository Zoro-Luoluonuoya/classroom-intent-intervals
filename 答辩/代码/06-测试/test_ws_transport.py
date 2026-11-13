"""真实 WebSocket 传输层测试：本地起一个 ws 服务，不依赖外部网络或凭据。

目的：mock transport 只能验证会话逻辑，验证不了握手 query、帧类型和真实
websockets 客户端行为。这个测试把三者放在本地闭环里跑一遍。
"""

from __future__ import annotations

import json
import threading
import time
import unittest
from urllib.parse import parse_qsl, urlsplit

try:
    from websockets.sync.server import serve
except ImportError:  # pragma: no cover - 依赖未装时跳过
    serve = None

from classroom_intent.adapters import SeewoAsrAdapter
from classroom_intent.asr import AsrConfig, AudioPacket, ListPacketSource, StreamPacer


class _Tickets:
    def get(self) -> str:
        return "probe-ticket"


class FakeClock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += max(0.0, seconds)


@unittest.skipIf(serve is None, "websockets 未安装")
class WebSocketTransportTests(unittest.TestCase):
    def test_handshake_query_and_frames_against_local_server(self) -> None:
        paths: list[str] = []
        received_text: list[str] = []
        server_ready = threading.Event()

        def handler(conn) -> None:
            paths.append(conn.request.path)
            server_ready.set()
            for message in conn:
                if isinstance(message, bytes):
                    conn.send(
                        json.dumps(
                            {
                                "code": 0,
                                "errorMsg": "success",
                                "data": {
                                    "voiceText": "请举手回答",
                                    "voiceId": "v1",
                                    "index": 0,
                                    "sliceType": 2,
                                    "startTime": 0,
                                    "endTime": 400,
                                    "finalFlag": 0,
                                },
                            },
                            ensure_ascii=False,
                        )
                    )
                else:
                    received_text.append(message)
                    conn.send(json.dumps({"type": "end"}))
                    break

        server = serve(handler, "127.0.0.1", 0)
        port = server.socket.getsockname()[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        clock = FakeClock()
        try:
            config = AsrConfig(
                ws_url=f"ws://127.0.0.1:{port}/websocket/v1/asr",
                model_type="TENCENT_SPEECH_RECOGNITION",
                voice_format="AAC",
                speed=3.0,
            )
            adapter = SeewoAsrAdapter(
                course_id="course_ws",
                config=config,
                packets=ListPacketSource(
                    [
                        AudioPacket(b"a" * 6400, 0, 200),
                        AudioPacket(b"b" * 6400, 200, 400),
                    ]
                ),
                ticket_provider=_Tickets(),
                env={"SEEWO_APP_ID": "aid", "SEEWO_USER_ID": "uid"},
                pacer=StreamPacer(3.0, 3000, clock, clock.sleep),
            )
            segments = list(adapter.iter_segments())
        finally:
            server.shutdown()
            thread.join(timeout=3)

        self.assertTrue(server_ready.is_set())
        self.assertEqual(len(segments), 1)
        self.assertEqual(segments[0].text, "请举手回答")
        self.assertEqual((segments[0].start_ms, segments[0].end_ms), (0, 400))
        self.assertEqual(received_text, ['{"type":"end"}'])

        params = dict(parse_qsl(urlsplit(paths[0]).query, keep_blank_values=True))
        self.assertEqual(params["app_id"], "aid")
        self.assertEqual(params["user_id"], "uid")
        self.assertEqual(params["ticket"], "probe-ticket")
        self.assertEqual(params["model_type"], "TENCENT_SPEECH_RECOGNITION")
        self.assertEqual(params["voice_format"], "AAC")
        for camel in ("appId", "userId", "modelType", "voiceFormat", "sampleRate"):
            self.assertNotIn(camel, params)
