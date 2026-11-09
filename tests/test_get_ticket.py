"""scripts/get_ticket.py 的行为测试：用本地桩服务，不触网、不碰真实凭据。"""

from __future__ import annotations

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
        }
        if "/boom" in self.path:
            self.send_response(500)
            self.end_headers()
            self.wfile.write(b'{"code":1}')
            return
        if "/other" in self.path:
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


if __name__ == "__main__":
    unittest.main()
