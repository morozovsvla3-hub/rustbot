import json
import math
import tempfile
import unittest
from pathlib import Path

import numpy as np

from bot.intent_recognition import Intent, IntentConfig, IntentRecognizer, normalize


class FakeEncoder:
    def __init__(self, vectors):
        self.vectors = vectors
        self.calls = []

    def encode(self, phrases, *, normalize_embeddings, show_progress_bar):
        assert normalize_embeddings
        self.calls.append(list(phrases))
        return np.array([self.vectors[phrase] for phrase in phrases])


class IntentRecognitionTests(unittest.TestCase):
    def setUp(self):
        self.encoder = FakeEncoder({
            "пауза": (1.0, 0.0),
            "поставь на паузу": (1.0, 0.0),
            "продолжи": (0.0, 1.0),
            "поставь музыку на паузу": (1.0, 0.0),
            "сделай что нибудь": (1 / math.sqrt(2), 1 / math.sqrt(2)),
            "какая сегодня погода": (-1.0, 0.0),
            "приостанови музыку": (0.9, math.sqrt(0.19)),
            "включи": (1.0, 0.0),
        })
        config = IntentConfig(Path("unused"), 0.08, False, (
            Intent("pause", ("пауза", "поставь на паузу"), 0.95, True),
            Intent("resume", ("продолжи",), 0.65, True),
            Intent("skip", ("следующий трек",), 0.65, False),
        ))
        self.recognizer = IntentRecognizer(config, self.encoder)

    def test_rank_distinct_intents_and_precompute_only_once(self):
        result = self.recognizer.classify("Ямс, поставь музыку на паузу!")
        self.assertEqual(result.accepted.intent, "pause")
        self.assertEqual(result.accepted.score, 1.0)
        self.assertEqual([m.intent for m in result.matches], ["pause", "resume"])
        self.recognizer.classify("пауза")
        self.assertEqual(self.encoder.calls, [
            ["пауза", "поставь на паузу", "продолжи"],
            ["поставь музыку на паузу"],
            ["пауза"],
        ])

    def test_reject_ambiguous_unknown_and_per_intent_threshold(self):
        self.assertEqual(self.recognizer.classify("сделай что нибудь").reason,
                         "below similarity threshold")
        self.assertEqual(self.recognizer.classify("какая сегодня погода").reason,
                         "below similarity threshold")
        self.assertEqual(self.recognizer.classify("приостанови музыку").reason,
                         "below similarity threshold")
        config = IntentConfig(Path("unused"), 0.08, False, (
            Intent("pause", ("пауза",), 0.65, True),
            Intent("resume", ("продолжи",), 0.65, True),
        ))
        result = IntentRecognizer(config, self.encoder).classify("сделай что нибудь")
        self.assertEqual(result.reason, "ambiguous match")
        self.assertEqual(result.margin, 0.0)

    def test_reject_negation_compounds_and_incomplete_words(self):
        self.assertEqual(self.recognizer.classify("Yams").reason, "empty transcript")
        self.assertEqual(self.recognizer.classify("не ставь на паузу").reason, "negated command")
        self.assertEqual(self.recognizer.classify("пауза и следующий трек").reason,
                         "possible compound command")
        self.assertEqual(self.recognizer.classify("Yams, пауза, следующий трек").reason,
                         "possible compound command")
        self.assertEqual(self.recognizer.classify("включи").reason,
                         "incomplete or unknown one-word command")

    def test_reject_opposite_volume_at_high_similarity(self):
        encoder = FakeEncoder({"громче": (1.0, 0.0), "сделай музыку тише": (1.0, 0.0)})
        config = IntentConfig(Path("unused"), 0.08, False, (
            Intent("volume_up", ("громче",), 0.65, True),
        ))
        result = IntentRecognizer(config, encoder).classify("сделай музыку тише")
        self.assertEqual(result.matches[0].score, 1.0)
        self.assertEqual(result.reason, "opposite volume direction")

    def test_config_load_validates_and_resolves_relative_model_path(self):
        settings = {
            "model_path": "models/local",
            "similarity_threshold": 0.7,
            "min_margin": 0.08,
            "debug": False,
            "intents": {"pause": {"examples": ["пауза"]}},
        }
        with tempfile.TemporaryDirectory(dir=Path.cwd()) as folder:
            path = Path(folder) / "intents.json"
            path.write_text(json.dumps(settings), encoding="utf-8-sig")
            config = IntentConfig.load(path)
            self.assertEqual(config.model_path, path.parent / "models" / "local")
            self.assertEqual(config.intents[0].threshold, 0.7)

            settings["intents"]["resume"] = {"examples": ["Ямс, пауза"]}
            path.write_text(json.dumps(settings), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "shared"):
                IntentConfig.load(path)

    def test_normalize_removes_only_leading_wake_word(self):
        self.assertEqual(normalize(" YAMS, Сделай погромче! "), "сделай погромче")
        self.assertEqual(normalize("песня ямс"), "песня ямс")


if __name__ == "__main__":
    unittest.main()
