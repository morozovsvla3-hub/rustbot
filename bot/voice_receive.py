from __future__ import annotations

import logging
import threading
import time
import wave
from itertools import count

import numpy as np
from datetime import datetime
from pathlib import Path

from discord.ext import voice_recv

log = logging.getLogger(__name__)
stream_generations = count()


class PerUserWaveSink(voice_recv.AudioSink):
    """Write each speaker's decoded Discord PCM to a separate WAV file."""

    def __init__(self, output_dir: Path, accepts_user) -> None:
        super().__init__()
        self.output_dir = output_dir
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self.started_at = datetime.now().strftime("%Y%m%d_%H%M%S")
        self._files: dict[int, wave.Wave_write] = {}
        self._paths: dict[int, Path] = {}
        self._lock = threading.Lock()
        self._accepts_user = accepts_user

    def wants_opus(self) -> bool:
        return False

    def write(self, user, data: voice_recv.VoiceData) -> None:
        if user is None or not data.pcm:
            return

        user_id = int(user.id)
        with self._lock:
            if not self._accepts_user(user_id):
                return
            wav_file = self._files.get(user_id)
            if wav_file is None:
                path = self.output_dir / f"{user_id}_{self.started_at}.wav"
                wav_file = wave.open(str(path), "wb")
                wav_file.setnchannels(2)
                wav_file.setsampwidth(2)
                wav_file.setframerate(48000)
                self._files[user_id] = wav_file
                self._paths[user_id] = path
                log.info("Started voice test recording for user %s: %s", user_id, path)

            wav_file.writeframesraw(data.pcm)

    def cleanup(self) -> None:
        with self._lock:
            for user_id, wav_file in list(self._files.items()):
                try:
                    wav_file.close()
                    log.info("Finished voice test recording for user %s: %s",
                             user_id, self._paths[user_id])
                except Exception:
                    log.exception("Failed to close voice test recording for user %s", user_id)
            self._files.clear()


class WakeWordSink(voice_recv.AudioSink):
    """Convert Discord PCM to 16 kHz mono and submit one active voice stream.

    Only one speaker stream is selected at a time per server. Other speakers
    are ignored until the selected stream has been quiet for a short interval.
    Speaker IDs are used only internally to avoid stitching unrelated voices;
    they are never sent to logs or notifications.
    """

    def __init__(self, guild_id: int, wake_word_service, speech, accepts_user) -> None:
        super().__init__()
        self.guild_id = guild_id
        self.wake_word_service = wake_word_service
        self.speech = speech
        self._accepts_user = accepts_user
        self._closed = False
        self._was_recognizing = False
        self._position = 0
        self._buffers: dict[int, bytearray] = {}
        self._pending_48k: dict[int, np.ndarray] = {}
        self._lock = threading.Lock()
        self._active_user_id: int | None = None
        self._active_last_packet = 0.0
        self._stream_generation = 0
        self._silence_reset_seconds = 0.8

    def wants_opus(self) -> bool:
        return False

    def write(self, user, data: voice_recv.VoiceData) -> None:
        if user is None or not data.pcm:
            return
        user_id = int(user.id)
        if not self._accepts_user(user_id):
            return
        try:
            stereo = np.frombuffer(data.pcm, dtype="<i2")
            stereo = stereo[: stereo.size - (stereo.size % 2)]
            if stereo.size == 0:
                return

            mono = stereo.reshape(-1, 2).astype(np.int32).mean(axis=1)
            now = time.monotonic()

            with self._lock:
                if self._closed or not self._accepts_user(user_id):
                    return
                command_user = self.speech.active_user(self.guild_id)
                if command_user is not None and command_user != user_id:
                    return
                same_source = user_id == self._active_user_id
                stream_expired = (
                    self._active_user_id is None
                    or now - self._active_last_packet >= self._silence_reset_seconds
                )

                if not same_source and not stream_expired and not self._was_recognizing and command_user is None:
                    # Do not interleave another speaker into the current
                    # model's streaming feature history.
                    return

                if not same_source or stream_expired or (self._was_recognizing and command_user is None):
                    self._active_user_id = user_id
                    self._stream_generation = next(stream_generations)
                    # Discard partial frame data from the previous visit to
                    # this speaker; never feed stale audio after a handoff.
                    self._buffers[user_id] = bytearray()
                    self._pending_48k.pop(user_id, None)
                self._was_recognizing = command_user is not None

                self._active_last_packet = now
                stream_id = (user_id, self._stream_generation)

                pending = self._pending_48k.get(user_id)
                if pending is not None and pending.size:
                    mono = np.concatenate((pending, mono))

                usable = mono.size - (mono.size % 3)
                if usable:
                    # Preserve the existing conversion path as requested.
                    mono_16k = np.rint(
                        mono[:usable].reshape(-1, 3).mean(axis=1)
                    ).clip(-32768, 32767).astype("<i2")
                    converted = mono_16k.tobytes()

                    buffer = self._buffers.setdefault(user_id, bytearray())
                    buffer.extend(converted)
                    frame_bytes = 1280 * 2
                    while len(buffer) >= frame_bytes:
                        frame = bytes(buffer[:frame_bytes])
                        del buffer[:frame_bytes]
                        self._position += 1
                        if self.speech.offer(self.guild_id, stream_id, self._position, frame):
                            self._was_recognizing = True
                        else:
                            self.wake_word_service.submit(
                                self.guild_id, stream_id, frame, self._position, self
                            )

                self._pending_48k[user_id] = mono[usable:].copy()
        except Exception:
            log.exception("Failed to prepare incoming audio for Yams")

    def is_current(self, stream_id) -> bool:
        with self._lock:
            return (
                not self._closed
                and stream_id == (self._active_user_id, self._stream_generation)
                and self._accepts_user(stream_id[0])
                and self.speech.active_user(self.guild_id) is None
            )

    def activate(self, stream_id, position: int) -> None:
        with self._lock:
            if (
                not self._closed
                and stream_id == (self._active_user_id, self._stream_generation)
                and self._accepts_user(stream_id[0])
            ):
                self._was_recognizing = self.speech.activate(self.guild_id, stream_id, position)

    def revoke(self, user_id: int) -> None:
        with self._lock:
            self._buffers.pop(user_id, None)
            self._pending_48k.pop(user_id, None)
            if self._active_user_id == user_id:
                self._active_user_id = None
            self.speech.cancel(self.guild_id, user_id)

    def cleanup(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
            self._buffers.clear()
            self._pending_48k.clear()
            self._active_user_id = None
            self.speech.cancel(self.guild_id)
