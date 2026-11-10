from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from classroom_intent.asr import load_env_file


class EnvLoaderTests(unittest.TestCase):
    def test_strips_inline_comments_and_quotes(self) -> None:
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / ".env"
            path.write_text(
                "SEEWO_APP_ID=abc\n"
                "SEEWO_USER_ID=probe-uid   # 临时占位\n"
                "SEEWO_TOKEN='quoted # not comment'\n",
                encoding="utf-8",
            )
            env = load_env_file(path, environ={})
        self.assertEqual(env["SEEWO_APP_ID"], "abc")
        self.assertEqual(env["SEEWO_USER_ID"], "probe-uid")
        self.assertEqual(env["SEEWO_TOKEN"], "quoted # not comment")

    def test_process_environment_overrides_file(self) -> None:
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / ".env"
            path.write_text("SEEWO_ASR_WS_URL=wss://file/asr\n", encoding="utf-8")
            env = load_env_file(path, environ={"SEEWO_ASR_WS_URL": "wss://env/asr"})
        self.assertEqual(env["SEEWO_ASR_WS_URL"], "wss://env/asr")
