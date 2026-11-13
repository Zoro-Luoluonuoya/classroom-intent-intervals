from __future__ import annotations

import wave
from pathlib import Path
import tempfile
import unittest

from classroom_intent.audio_qc import (
    IndexedAudio,
    check_audio,
    file_md5,
    parse_audio_index,
    summarize,
)


def make_wav(path: Path, seconds: int = 10, rate: int = 16_000) -> None:
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        handle.writeframes(b"\x00\x00" * rate * seconds)


class AudioQcTests(unittest.TestCase):
    def test_parse_index_handles_bom_and_types(self) -> None:
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "index.csv"
            path.write_text(
                "序号,文件名,课程ID,时长秒,大小MB,MD5\n"
                "001,a.mp4,cid1,12.5,0.5,abcd\n",
                encoding="utf-8-sig",
            )
            rows = parse_audio_index(path)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].course_id, "cid1")
        self.assertEqual(rows[0].duration_s, 12.5)
        self.assertEqual(rows[0].md5, "abcd")

    def test_check_audio_passes_matching_wav(self) -> None:
        with tempfile.TemporaryDirectory() as root:
            raw = Path(root)
            path = raw / "sample.wav"
            make_wav(path, seconds=10)
            item = IndexedAudio(
                seq="001",
                filename="sample.wav",
                course_id="cid",
                duration_s=10.0,
                size_mb=path.stat().st_size / (1024 * 1024),
                md5=file_md5(path),
            )
            checks = check_audio(raw, [item], require_format="")
        self.assertTrue(checks[0].ok, checks[0].problems)
        self.assertEqual(checks[0].channels, 1)
        self.assertEqual(checks[0].sample_rate, 16_000)
        self.assertTrue(checks[0].md5_ok)

    def test_missing_and_mismatch_are_reported(self) -> None:
        with tempfile.TemporaryDirectory() as root:
            raw = Path(root)
            missing = IndexedAudio("001", "missing.mp4", "cid1", 10, 1, "x")
            checks = check_audio(raw, [missing], verify_md5=False)
        self.assertFalse(checks[0].ok)
        self.assertIn("文件不存在", checks[0].problems)
        self.assertEqual(summarize(checks)["failed"], 1)
