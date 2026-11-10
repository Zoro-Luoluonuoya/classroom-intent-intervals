"""scripts/get_ticket.py 的行为测试：用本地桩服务，不触网、不碰真实凭据。"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "get_ticket.py"
BASE_ENV = {
    "SEEWO_APP_ID": "aid-test",
    "SEEWO_USER_ID": "uid-test",
    "SEEWO_APP_KEY": "key-test",
    "SEEWO_APP_SECRET": "secret-test",
    "SEEWO_TICKET_API_HEADERS": '{"Content-Type": "application/json", "X-App-Key": "{app_key}"}',
    "SEEWO_TICKET_API_BODY": '{"appId": "{app_id}", "sign": "{app_secret}"}',
}


class _Handler(BaseHTTPRequestHandler):
    seen: dict[str, str] = {}

    def log_message(self, *args):  # 静音
        pass

    def _respond(self):
        length = int(self.headers.get("Content-Length") or 0)
        _Handler.seen = {
            "method": self.command,
            "path": self.path,
            "body": self.rfile.read(length).decode() if length else "",
            "app_key": self.headers.get("X-App-Key", ""),
            "headers": {k.lower(): v for k, v in self.headers.items()},
        }
        if "/boom" in self.path:
            self.send_response(500)
            self.end_headers()
            self.wfile.write(b'{"code":1}')
            return
        if "/denied" in self.path:
            payload = {
                "code": "400",
                "subCode": "auth.sign.invalid",
                "message": "sign 校验失败",
                "body": None,
            }
        elif "/access" in self.path:
            payload = {"code": "200", "body": {"ticket": "T-NATIVE", "expireTime": 5}}
        elif "/other" in self.path:
            payload = {"data": {"other": "x"}}
        elif "/nested" in self.path:
            payload = {"data": {"list": [{"token": "T-NESTED"}]}}
        else:
            payload = {"code": 0, "data": {"ticket": "T-OK", "expire": 5}}
        raw = json.dumps(payload).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(raw)

    do_POST = _respond
    do_GET = _respond


class GetTicketTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = HTTPServer(("127.0.0.1", 0), _Handler)
        cls.base = f"http://127.0.0.1:{cls.server.server_address[1]}"
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()

    def run_script(self, **overrides):
        env = {**os.environ, **BASE_ENV, **overrides}
        return subprocess.run(
            [sys.executable, str(SCRIPT)], capture_output=True, text=True, env=env
        )

    def test_returns_ticket_from_dotted_field(self):
        proc = self.run_script(
            SEEWO_TICKET_API_URL=f"{self.base}/ticket",
            SEEWO_TICKET_RESPONSE_FIELD="data.ticket",
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stdout.strip(), "T-OK")
        self.assertEqual(_Handler.seen["app_key"], "key-test")
        self.assertIn('"appId": "aid-test"', _Handler.seen["body"])
        self.assertIn('"sign": "secret-test"', _Handler.seen["body"])

    def test_supports_list_index_in_path(self):
        proc = self.run_script(
            SEEWO_TICKET_API_URL=f"{self.base}/nested",
            SEEWO_TICKET_RESPONSE_FIELD="data.list.0.token",
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stdout.strip(), "T-NESTED")

    def test_get_puts_body_fields_into_query(self):
        proc = self.run_script(
            SEEWO_TICKET_API_URL=f"{self.base}/g",
            SEEWO_TICKET_API_METHOD="GET",
            SEEWO_TICKET_RESPONSE_FIELD="data.ticket",
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(_Handler.seen["method"], "GET")
        self.assertIn("appId=aid-test", _Handler.seen["path"])

    def test_missing_field_exit_4_shows_actual_fields(self):
        proc = self.run_script(
            SEEWO_TICKET_API_URL=f"{self.base}/other",
            SEEWO_TICKET_RESPONSE_FIELD="data.ticket",
        )
        self.assertEqual(proc.returncode, 4)
        self.assertEqual(proc.stdout, "")
        self.assertIn("other", proc.stderr)

    def test_http_error_exit_3(self):
        proc = self.run_script(SEEWO_TICKET_API_URL=f"{self.base}/boom")
        self.assertEqual(proc.returncode, 3)

    def test_missing_credentials_exit_2(self):
        proc = self.run_script(SEEWO_APP_ID="", SEEWO_TICKET_API_URL=f"{self.base}/ticket")
        self.assertEqual(proc.returncode, 2)
        self.assertIn("SEEWO_APP_ID", proc.stderr)

    def test_show_request_never_leaks_secrets(self):
        env = {**os.environ, **BASE_ENV, "SEEWO_TICKET_API_URL": f"{self.base}/ticket"}
        proc = subprocess.run(
            [sys.executable, str(SCRIPT), "--show-request"],
            capture_output=True,
            text=True,
            env=env,
        )
        self.assertEqual(proc.returncode, 0)
        self.assertNotIn("secret-test", proc.stderr)
        self.assertNotIn("key-test", proc.stderr)


class NativeTicketTest(unittest.TestCase):
    """native 模式：按官方鉴权规则（sign=md5(appId&appSecret&timestamp) + 四个 x-open-* 头）。"""

    @classmethod
    def setUpClass(cls):
        cls.server = HTTPServer(("127.0.0.1", 0), _Handler)
        cls.base = f"http://127.0.0.1:{cls.server.server_address[1]}"
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()

    def run_native(self, path="/api/v1/ticket/access", **overrides):
        env = {
            **os.environ,
            "SEEWO_APP_ID": "aid-test",
            "SEEWO_USER_ID": "uid-test",
            "SEEWO_APP_SECRET": "secret-test",
            "SEEWO_TICKET_API_PATH": path,
            "SEEWO_AUTH_HOST": self.base,
            "SEEWO_TICKET_API_URL": "",
            **overrides,
        }
        return subprocess.run(
            [sys.executable, str(SCRIPT)], capture_output=True, text=True, env=env
        )

    def test_native_sends_signed_headers_and_empty_body(self):
        proc = self.run_native()
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stdout.strip(), "T-NATIVE")

        seen = _Handler.seen
        self.assertEqual(seen["method"], "POST")
        self.assertEqual(seen["path"], "/api/v1/ticket/access")
        self.assertEqual(seen["body"], "")
        headers = seen["headers"]
        self.assertEqual(headers.get("x-open-appid"), "aid-test")
        self.assertEqual(headers.get("x-open-userid"), "uid-test")
        self.assertIn("application/json", headers.get("content-type", ""))

        ts = headers.get("x-open-timestamp", "")
        self.assertTrue(ts.isdigit() and len(ts) == 13, ts)
        expected = hashlib.md5(f"appId=aid-test&appSecret=secret-test&timestamp={ts}".encode()).hexdigest()
        self.assertEqual(headers.get("x-open-sign"), expected)

    def test_native_sign_uses_lowercase_hex(self):
        proc = self.run_native()
        self.assertEqual(proc.returncode, 0, proc.stderr)
        sign = _Handler.seen["headers"].get("x-open-sign", "")
        self.assertEqual(sign, sign.lower())
        self.assertEqual(len(sign), 32)

    def test_native_rejects_when_code_not_200(self):
        proc = self.run_native(path="/denied")
        self.assertEqual(proc.returncode, 3)
        self.assertEqual(proc.stdout, "")
        self.assertIn("auth.sign.invalid", proc.stderr)

    def test_native_requires_app_secret(self):
        proc = self.run_native(SEEWO_APP_SECRET="")
        self.assertEqual(proc.returncode, 2)
        self.assertIn("SEEWO_APP_SECRET", proc.stderr)

    def test_native_show_request_masks_sign(self):
        env = {
            **os.environ,
            "SEEWO_APP_ID": "aid-test",
            "SEEWO_USER_ID": "uid-test",
            "SEEWO_APP_SECRET": "secret-test",
            "SEEWO_AUTH_HOST": self.base,
            "SEEWO_TICKET_API_URL": "",
        }
        proc = subprocess.run(
            [sys.executable, str(SCRIPT), "--show-request"],
            capture_output=True,
            text=True,
            env=env,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertNotIn("secret-test", proc.stderr)
        self.assertIn("***", proc.stderr)


if __name__ == "__main__":
    unittest.main()
