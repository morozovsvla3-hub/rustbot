from __future__ import annotations

import asyncio
import json
import logging
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from bot.config import (
    SPEECH_MAX_SECONDS,
    SPEECH_PREROLL_FRAMES,
    SPEECH_RMS_THRESHOLD,
    SPEECH_SILENCE_SECONDS,
    SPEECH_START_SECONDS,
)

log = logging.getLogger(__name__)
SAMPLE_RATE = 16000
MAX_PENDING_FRAMES = 64


@dataclass
class RecognitionSession:
    stream: tuple[int, int]
    trigger_time: float
    pending: deque[tuple[int, float, bytes]]
    trigger_position: int
    last_speech: float | None = None
    recognizer: object | None = None
    segments: list[str] = field(default_factory=list)


class SpeechRecognitionService:
    def __init__(self, model_path: Path, on_transcript) -> None:
        self.model_path = model_path
        self.on_transcript = on_transcript
        self._model = None
        self._recognizer_class = None
        self._condition = threading.Condition()
        self._history = {}
        self._sessions: dict[int, RecognitionSession] = {}
        self._worker = None
        self._stopping = False

    async def start(self) -> None:
        try:
            await asyncio.to_thread(self._load_model)
        except Exception:
            log.exception("Vosk unavailable. Check the configured model directory: %s", self.model_path)
            return
        self._worker = threading.Thread(target=self._run, name="vosk-recognition", daemon=True)
        self._worker.start()
        log.info("Vosk ready")

    def _load_model(self) -> None:
        from vosk import KaldiRecognizer, Model

        self._model = Model(str(self.model_path))
        self._recognizer_class = KaldiRecognizer

    def active_user(self, guild_id: int) -> int | None:
        with self._condition:
            session = self._sessions.get(guild_id)
            return session.stream[0] if session else None

    def offer(self, guild_id: int, stream, position: int, frame: bytes) -> bool:
        """Return whether this frame belongs to the recognition period."""
        with self._condition:
            if self._worker is None or self._stopping:
                return False
            item = (position, time.monotonic(), frame)
            session = self._sessions.get(guild_id)
            if session is not None:
                if session.stream[0] == stream[0]:
                    if len(session.pending) >= MAX_PENDING_FRAMES:
                        self._sessions.pop(guild_id)
                        log.warning("Vosk command discarded after audio queue overflow")
                    else:
                        session.pending.append(item)
                    self._condition.notify()
                return True

            previous_stream, history = self._history.get(guild_id, (None, None))
            if previous_stream != stream:
                history = deque(maxlen=SPEECH_PREROLL_FRAMES)
                self._history[guild_id] = (stream, history)
            history.append(item)
            return False

    def activate(self, guild_id: int, stream, position: int) -> bool:
        with self._condition:
            if self._stopping or guild_id in self._sessions:
                return False
            current_stream, history = self._history.get(guild_id, (None, ()))
            if current_stream != stream:
                return False
            for index, captured, _ in history:
                if index == position and time.monotonic() - captured < SPEECH_START_SECONDS:
                    earliest = captured - SPEECH_PREROLL_FRAMES * 0.08
                    replay = deque(item for item in history if item[1] >= earliest)
                    self._sessions[guild_id] = RecognitionSession(
                        stream, captured, replay, position
                    )
                    self._history.pop(guild_id)
                    self._condition.notify()
                    return True
            return False

    def cancel(self, guild_id: int, user_id: int | None = None) -> None:
        with self._condition:
            stream, _ = self._history.get(guild_id, (None, None))
            if stream is not None and (user_id is None or stream[0] == user_id):
                self._history.pop(guild_id)
            session = self._sessions.get(guild_id)
            if session is not None and (user_id is None or session.stream[0] == user_id):
                self._sessions.pop(guild_id)
            self._condition.notify()

    def _run(self) -> None:
        while True:
            with self._condition:
                self._condition.wait_for(
                    lambda: self._stopping or any(s.pending for s in self._sessions.values()),
                    timeout=0.05,
                )
                if self._stopping:
                    return
                work = [(guild, session, session.pending.popleft() if session.pending else None)
                        for guild, session in self._sessions.items()]
            for guild_id, session, item in work:
                with self._condition:
                    if self._sessions.get(guild_id) is not session:
                        continue
                try:
                    self._process(guild_id, session, item)
                except Exception:
                    log.exception("Vosk command recognition failed")
                    self._finish(guild_id, session, "")

    def _process(self, guild_id: int, session: RecognitionSession, item) -> None:
        now = time.monotonic()
        if now - session.trigger_time >= SPEECH_MAX_SECONDS:
            self._finalize(guild_id, session)
            return
        if item is not None:
            position, now, frame = item
            if session.recognizer is None:
                session.recognizer = self._recognizer_class(self._model, SAMPLE_RATE)
            if position > session.trigger_position:
                samples = np.frombuffer(frame, dtype="<i2").astype(np.float32)
                if np.sqrt(np.mean(samples * samples)) >= SPEECH_RMS_THRESHOLD:
                    session.last_speech = now
            if session.recognizer.AcceptWaveform(frame):
                session.segments.append(json.loads(session.recognizer.Result())["text"])
                if session.last_speech is not None:
                    self._finalize(guild_id, session)
                    return

        if session.last_speech is None and now - session.trigger_time >= SPEECH_START_SECONDS:
            # A short command can fit in the same frame as the wake detection.
            self._finalize(guild_id, session)
        elif session.last_speech is not None and now - session.last_speech >= SPEECH_SILENCE_SECONDS:
            self._finalize(guild_id, session)

    def _finalize(self, guild_id: int, session: RecognitionSession) -> None:
        if session.recognizer is not None:
            session.segments.append(json.loads(session.recognizer.FinalResult())["text"])
        self._finish(guild_id, session, " ".join(filter(None, session.segments)).strip())

    def _finish(self, guild_id: int, session: RecognitionSession, transcript: str) -> None:
        with self._condition:
            if self._sessions.get(guild_id) is not session:
                return
            self._sessions.pop(guild_id)
        if transcript:
            self.on_transcript(guild_id, session.stream[0], transcript)

    async def close(self) -> None:
        with self._condition:
            self._stopping = True
            self._sessions.clear()
            self._history.clear()
            self._condition.notify()
        if self._worker is not None:
            await asyncio.to_thread(self._worker.join)
