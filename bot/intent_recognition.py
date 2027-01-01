from __future__ import annotations

import json
import math
import re
import time
import unicodedata
from dataclasses import dataclass
from pathlib import Path

import numpy as np


WAKE_PREFIX = re.compile(r"^(?:yams|yahms|ямс|ямз|йамс|йэмс|эмс)\b[\s,.:!?-]*")
NEGATION = re.compile(r"\b(?:не|нет|нельзя|никогда|ни|без)\b")
COMPOUND = re.compile(r"\b(?:и|или|либо|затем|потом|после этого|а еще)\b")
CLAUSE_BREAK = re.compile(r"\w\s*[,;.!?]+\s*\w")
VOLUME_UP = re.compile(r"\b(?:громче|погромче|увелич\w*|прибав\w*|повыс\w*|подним\w*|поднять)\b")
VOLUME_DOWN = re.compile(r"\b(?:тише|потише|уменьш\w*|убав\w*|пониз\w*|сниз\w*|опуст\w*)\b")


def _strip_wake_word(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).casefold().replace("ё", "е")
    return WAKE_PREFIX.sub("", text.strip(), count=1)


def normalize(text: str) -> str:
    text = _strip_wake_word(text)
    return " ".join(re.findall(r"[^\W_]+", text))


@dataclass(frozen=True)
class Intent:
    name: str
    examples: tuple[str, ...]
    threshold: float
    enabled: bool


@dataclass(frozen=True)
class IntentConfig:
    model_path: Path
    min_margin: float
    debug: bool
    intents: tuple[Intent, ...]

    @classmethod
    def load(cls, path: Path) -> IntentConfig:
        with path.open(encoding="utf-8-sig") as file:
            raw = json.load(file)
        if not isinstance(raw, dict):
            raise ValueError("Intent configuration must be a JSON object")

        threshold = _number(raw.get("similarity_threshold"), "similarity_threshold", -1, 1)
        margin = _number(raw.get("min_margin"), "min_margin", 0, 2)
        model_path = raw.get("model_path")
        if not isinstance(model_path, str) or not model_path.strip():
            raise ValueError("model_path must point to an extracted local model directory")
        debug = raw.get("debug", False)
        if not isinstance(debug, bool):
            raise ValueError("debug must be true or false")

        entries = raw.get("intents")
        if not isinstance(entries, dict) or not entries:
            raise ValueError("intents must be a nonempty object keyed by intent ID")
        intents = []
        owners = {}
        for name, entry in entries.items():
            if not re.fullmatch(r"[a-z][a-z0-9_]*", name) or not isinstance(entry, dict):
                raise ValueError(f"Invalid intent entry: {name!r}")
            enabled = entry.get("enabled", True)
            if not isinstance(enabled, bool):
                raise ValueError(f"{name}.enabled must be true or false")
            examples = entry.get("examples")
            if not isinstance(examples, list) or not examples or not all(
                isinstance(example, str) and normalize(example) for example in examples
            ):
                raise ValueError(f"{name}.examples must contain nonempty phrases")
            if enabled:
                for example in examples:
                    existing = owners.setdefault(normalize(example), name)
                    if existing != name:
                        raise ValueError(f"An example is shared by enabled intents {existing} and {name}")
            override = _number(entry.get("threshold", threshold), f"{name}.threshold", -1, 1)
            intents.append(Intent(name, tuple(examples), override, enabled))

        return cls((path.resolve().parent / model_path).resolve(), margin, debug, tuple(intents))


def _number(value, name: str, minimum: float, maximum: float) -> float:
    if type(value) not in (int, float) or not minimum <= value <= maximum or not math.isfinite(value):
        raise ValueError(f"{name} must be a finite number from {minimum} to {maximum}")
    return float(value)


@dataclass(frozen=True)
class IntentMatch:
    intent: str
    score: float
    example: str
    threshold: float


@dataclass(frozen=True)
class Classification:
    accepted: IntentMatch | None
    matches: tuple[IntentMatch, ...]
    margin: float | None
    reason: str | None
    elapsed_ms: float


class IntentRecognizer:
    def __init__(self, config: IntentConfig, encoder) -> None:
        self.config = config
        self._encoder = encoder
        self._intents = tuple(intent for intent in config.intents if intent.enabled)
        examples = [normalize(example) for intent in self._intents for example in intent.examples]
        self._one_word_examples = {example for example in examples if " " not in example}
        self._example_embeddings = self._encode(examples) if examples else None

    @classmethod
    def load(cls, config_path: Path) -> IntentRecognizer:
        config = IntentConfig.load(config_path)
        if not config.model_path.is_dir():
            raise FileNotFoundError(f"Local intent model directory is missing: {config.model_path}")

        from sentence_transformers import SentenceTransformer

        encoder = SentenceTransformer(
            str(config.model_path), device="cpu", local_files_only=True, trust_remote_code=False
        )
        return cls(config, encoder)

    def _encode(self, phrases: list[str]) -> np.ndarray:
        vectors = np.asarray(
            self._encoder.encode(phrases, normalize_embeddings=True, show_progress_bar=False)
        )
        if vectors.ndim != 2 or vectors.shape[0] != len(phrases) or not np.isfinite(vectors).all():
            raise ValueError("Intent model returned invalid embeddings")
        return vectors

    def classify(self, transcript: str, *, rank_rejected: bool = False) -> Classification:
        started = time.perf_counter()
        text = normalize(transcript)
        reason = None
        if not text:
            reason = "empty transcript"
        elif NEGATION.search(text):
            reason = "negated command"
        elif (COMPOUND.search(text) or CLAUSE_BREAK.search(_strip_wake_word(transcript))
              or (VOLUME_UP.search(text) and VOLUME_DOWN.search(text))):
            reason = "possible compound command"
        elif self._example_embeddings is None:
            reason = "no enabled intents"

        ranked = ()
        margin = None
        accepted = None
        if text and self._example_embeddings is not None and (reason is None or rank_rejected):
            ranked = self._rank(text)
            best = ranked[0]
            if len(ranked) > 1:
                margin = best.score - ranked[1].score
            if reason is None:
                example = normalize(best.example)
                if " " not in text and text not in self._one_word_examples:
                    reason = "incomplete or unknown one-word command"
                elif ((VOLUME_UP.search(text) and VOLUME_DOWN.search(example))
                      or (VOLUME_DOWN.search(text) and VOLUME_UP.search(example))):
                    reason = "opposite volume direction"
                elif best.score < best.threshold:
                    reason = "below similarity threshold"
                elif margin is not None and (margin <= 0 or margin < self.config.min_margin):
                    reason = "ambiguous match"
                else:
                    accepted = best

        return Classification(accepted, ranked, margin, reason, (time.perf_counter() - started) * 1000)

    def _rank(self, text: str) -> tuple[IntentMatch, ...]:
        vector = self._encode([text])[0]
        # Unit-normalized vectors make the dot product equal cosine similarity.
        scores = np.clip(self._example_embeddings @ vector, -1.0, 1.0)
        matches = []
        offset = 0
        for intent in self._intents:
            end = offset + len(intent.examples)
            best = int(np.argmax(scores[offset:end]))
            matches.append(IntentMatch(intent.name, float(scores[offset + best]),
                                       intent.examples[best], intent.threshold))
            offset = end
        return tuple(sorted(matches, key=lambda match: match.score, reverse=True))
