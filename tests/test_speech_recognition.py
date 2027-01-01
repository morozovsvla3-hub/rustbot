import json
import unittest
from pathlib import Path
from unittest.mock import patch

from bot.speech_recognition import SpeechRecognitionService


class FakeRecognizer:
    def __init__(self, model, sample_rate):
        assert sample_rate == 16000
        self.frames = []

    def AcceptWaveform(self, frame):
        self.frames.append(frame)
        return False

    def FinalResult(self):
        return json.dumps({"text": "включи музыку" if self.frames else ""})


class SpeechRecognitionTests(unittest.TestCase):
    def setUp(self):
        self.now = 100.0
        clock = patch("bot.speech_recognition.time.monotonic", side_effect=lambda: self.now)
        clock.start()
        self.addCleanup(clock.stop)
        self.results = []
        self.service = SpeechRecognitionService(Path("fake-model"), lambda *result: self.results.append(result))
        self.service._worker = object()
        self.service._recognizer_class = FakeRecognizer
        self.speaker = (10, 1)
        self.other = (20, 2)
        self.frame = (1000).to_bytes(2, "little", signed=True) * 1280

    def activate(self):
        self.assertFalse(self.service.offer(1, self.speaker, 1, self.frame))
        self.assertTrue(self.service.activate(1, self.speaker, 1))
        return self.service._sessions[1]

    def drain(self, session):
        while session.pending:
            self.service._process(1, session, session.pending.popleft())

    def test_replay_and_speaker_isolation_then_silence(self):
        session = self.activate()
        self.now += 0.08
        self.assertTrue(self.service.offer(1, self.other, 2, bytes(len(self.frame))))
        self.assertTrue(self.service.offer(1, self.speaker, 3, self.frame))
        self.drain(session)
        self.assertEqual(session.recognizer.frames, [self.frame, self.frame])
        self.now += 1.0
        self.service._process(1, session, None)
        self.assertEqual(self.results, [(1, 10, "включи музыку")])
        self.assertIsNone(self.service.active_user(1))
        self.assertFalse(self.service.offer(1, self.other, 4, self.frame))

    def test_cancel_suppresses_in_flight_result_and_stale_trigger(self):
        session = self.activate()
        self.drain(session)
        self.service.cancel(1, self.speaker[0])
        self.service._finalize(1, session)
        self.assertEqual(self.results, [])
        self.assertFalse(self.service.activate(1, self.speaker, 1))

    def test_empty_result_releases_session(self):
        session = self.activate()
        session.pending.clear()
        self.now += 2.1
        self.service._process(1, session, None)
        self.assertEqual(self.results, [])
        self.assertIsNone(self.service.active_user(1))

    def test_hard_timeout_during_continuous_speech(self):
        session = self.activate()
        for position in range(2, 110):
            self.now += 0.08
            self.service.offer(1, self.speaker, position, self.frame)
            self.drain(session)
            if self.service.active_user(1) is None:
                break
        self.assertEqual(len(self.results), 1)
        self.assertIsNone(self.service.active_user(1))


if __name__ == "__main__":
    unittest.main()
