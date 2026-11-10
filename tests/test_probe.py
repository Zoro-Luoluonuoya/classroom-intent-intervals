from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from classroom_intent.models import TranscriptSegment
from classroom_intent.probe import probe_voice_formats


def segment(start: int = 0, end: int = 400) -> TranscriptSegment:
    return TranscriptSegment(
        course_id="probe",
        voice_id="v",
        index=0,
        start_ms=start,
        end_ms=end,
        text="请举手回答",
        stable=True,
        final=False,
    )


class ProbeTests(unittest.TestCase):
    def _audio(self) -> Path:
        root = Path(tempfile.mkdtemp())
        path = root / "sample.mp4"
        path.write_bytes(b"x" * 200_000)
        return path

    def test_tries_candidates_in_order_and_stops_on_first_stable(self) -> None:
        calls = []

        def factory(candidate, packets, env):
            calls.append(candidate)
            if candidate == "AAC":
                raise RuntimeError("voice_format rejected")
            list(packets.iter_packets())

            def gen():
                yield segment()

            return gen()

        results = probe_voice_formats(
            audio_path=self._audio(),
            duration_ms=2000,
            candidates=["AAC", "aac", "16"],
            env={"SEEWO_ASR_PACKET_MS": "200", "SEEWO_ASR_SAMPLE_RATE": "16000"},
            adapter_factory=factory,
        )
        self.assertEqual(calls, ["AAC", "aac"])
        self.assertEqual([item.voice_format for item in results], ["AAC", "aac"])
        self.assertFalse(results[0].ok)
        self.assertIn("rejected", results[0].error)
        self.assertTrue(results[1].ok)
        self.assertEqual(results[1].first_text, "请举手回答")
        self.assertGreater(results[1].bytes_sent, 0)
        self.assertGreaterEqual(results[1].packets_sent, 1)

    def test_all_candidates_fail(self) -> None:
        def factory(candidate, packets, env):
            raise RuntimeError("no stable result")

        results = probe_voice_formats(
            audio_path=self._audio(),
            duration_ms=1000,
            candidates=["AAC", "aac"],
            env={},
            adapter_factory=factory,
        )
        self.assertEqual(len(results), 2)
        self.assertTrue(all(not item.ok for item in results))
