from __future__ import annotations

import asyncio
import logging
import queue
import threading
import time
from pathlib import Path
from typing import TYPE_CHECKING

import numpy as np

if TYPE_CHECKING:
    from discord.ext.commands import Bot

log = logging.getLogger(__name__)

FRAME_SAMPLES = 1280                 # 80 ms at 16 kHz
WAKE_THRESHOLD = 0.1
WAKE_COOLDOWN_SECONDS = 5.0
QUEUE_MAX_FRAMES = 96                # 7.68 seconds maximum queued audio
STREAM_SILENCE_RESET_SECONDS = 0.8   # new speaker / long pause = new stream
CANDIDATE_LOG_THRESHOLD = 0.05

# A None frame releases a
# guild's model after /wake_stop. stream_id is internal routing only; it is
# never logged, displayed, or used to identify the person who triggered Yams.


class WakeWordService:
    """One streaming model per active guild, never one model per speaker.

    A guild's sink selects one active speaker stream at a time. When the source
    changes (or goes quiet), the worker resets that guild's model before
    accepting the next stream. This avoids stitching unrelated voices together
    while keeping model count independent of the number of speakers.
    """

    def __init__(self, bot: Bot, model_path: Path) -> None:
        self.bot = bot
        self.model_path = model_path
        self._models: dict[int, object] = {}
        self._spare_model = None
        self._model_class = None
        self._queue: queue.Queue = queue.Queue(
            maxsize=QUEUE_MAX_FRAMES
        )
        self._worker: threading.Thread | None = None
        self._stop = threading.Event()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._startup_error: Exception | None = None
        self._target_channels: dict[int, int] = {}
        self._last_detection: dict[int, float] = {}
        self._last_candidate_log: dict[int, float] = {}
        self._last_queue_warning = 0.0
        self._stats_lock = threading.Lock()

    @property
    def ready(self) -> bool:
        return self._worker is not None and self._worker.is_alive()

    @property
    def startup_error(self) -> Exception | None:
        return self._startup_error

    async def start(self) -> bool:
        if self.ready:
            return True
        self._loop = asyncio.get_running_loop()
        try:
            await asyncio.to_thread(self._load_first_model)
        except Exception as exc:
            self._startup_error = exc
            log.exception("Could not load the Yams wake-word model")
            return False

        self._stop.clear()
        self._worker = threading.Thread(
            target=self._worker_main,
            name="yams-wakeword-inference",
            daemon=True,
        )
        self._worker.start()
        log.info(
            "Yams ready | threshold=%.2f | cooldown=%.1fs | model=per-active-server",
            WAKE_THRESHOLD,
            WAKE_COOLDOWN_SECONDS,
        )
        return True

    def _load_first_model(self) -> None:
        if not self.model_path.is_file():
            raise FileNotFoundError(f"Wake-word model not found: {self.model_path}")
        from openwakeword.model import Model

        self._model_class = Model
        self._spare_model = Model(
            wakeword_models=[str(self.model_path)],
            inference_framework="onnx",
        )

    def set_target_channel(self, guild_id: int, channel_id: int) -> None:
        self._target_channels[guild_id] = channel_id

    def target_channel(self, guild_id: int) -> int | None:
        return self._target_channels.get(guild_id)

    def clear_target_channel(self, guild_id: int) -> None:
        self._target_channels.pop(guild_id, None)
        # FIFO ordering ensures already-submitted frames are processed before
        # the release marker. The worker then drops the model for this guild.
        self._enqueue_control((guild_id, None, None, 0, None))

    def submit(self, guild_id: int, stream_id: object, frame: bytes, position: int, sink) -> None:
        if not self.ready or self._stop.is_set():
            return
        item = (guild_id, stream_id, frame, position, sink)
        try:
            self._queue.put_nowait(item)
        except queue.Full:
            # Prefer recent audio over a growing backlog: stale audio creates
            # delayed detections and makes the model appear unresponsive.
            try:
                self._queue.get_nowait()
            except queue.Empty:
                pass
            try:
                self._queue.put_nowait(item)
            except queue.Full:
                pass
            now = time.monotonic()
            if now - self._last_queue_warning >= 30.0:
                log.warning("Yams inference overloaded | old audio frames are being dropped")
                self._last_queue_warning = now

    def _enqueue_control(self, item: tuple) -> None:
        try:
            self._queue.put_nowait(item)
        except queue.Full:
            # Release markers must not be lost. Drop one stale frame to make room.
            try:
                self._queue.get_nowait()
            except queue.Empty:
                pass
            try:
                self._queue.put_nowait(item)
            except queue.Full:
                pass

    def _get_model(self, guild_id: int):
        model = self._models.get(guild_id)
        if model is not None:
            return model
        if self._spare_model is not None:
            model, self._spare_model = self._spare_model, None
        else:
            model = self._model_class(
                wakeword_models=[str(self.model_path)],
                inference_framework="onnx",
            )
        self._models[guild_id] = model
        log.info("Yams inference stream initialized | server=%s", guild_id)
        return model

    def _worker_main(self) -> None:
        # Keep the currently selected source token for each guild. The sink
        # sends a new token after a source switch or a long silence.
        active_streams: dict[int, object] = {}

        while not self._stop.is_set():
            try:
                item = self._queue.get(timeout=0.25)
            except queue.Empty:
                continue
            if item is None:
                break

            guild_id, stream_id, frame, position, sink = item
            if frame is None:
                self._models.pop(guild_id, None)
                active_streams.pop(guild_id, None)
                model = None
                self._last_detection.pop(guild_id, None)
                self._last_candidate_log.pop(guild_id, None)
                log.info("Yams inference stream released | server=%s", guild_id)
                continue

            if not sink.is_current(stream_id):
                continue

            try:
                model = self._get_model(guild_id)
                if active_streams.get(guild_id) != stream_id:
                    # No replay: a new source starts with a clean preprocessor
                    # and prediction buffer, then streams continuously.
                    model.reset()
                    active_streams[guild_id] = stream_id

                samples = np.frombuffer(frame, dtype="<i2")
                if samples.size != FRAME_SAMPLES:
                    log.debug(
                        "Skipping malformed Yams frame | server=%s | samples=%d",
                        guild_id,
                        samples.size,
                    )
                    continue

                prediction = model.predict(samples)
                score = max((float(v) for v in prediction.values()), default=0.0)
                now = time.monotonic()
                last_detection = self._last_detection.get(guild_id, 0.0)
                cooldown_remaining = max(
                    0.0, WAKE_COOLDOWN_SECONDS - (now - last_detection)
                )

                # Candidate diagnostics are DEBUG only, rate-limited. Normal
                # INFO logs contain startup, detections, and real failures.
                last_candidate = self._last_candidate_log.get(guild_id, 0.0)
                if score >= CANDIDATE_LOG_THRESHOLD and now - last_candidate >= 2.0:
                    log.debug(
                        "Yams near-hit | server=%s | score=%.3f | threshold=%.2f | cooldown=%.1fs",
                        guild_id,
                        score,
                        WAKE_THRESHOLD,
                        cooldown_remaining,
                    )
                    self._last_candidate_log[guild_id] = now

                if score >= WAKE_THRESHOLD and cooldown_remaining <= 0.0 and sink.is_current(stream_id):
                    self._last_detection[guild_id] = now
                    log.info(
                        "YAMS DETECTED | server=%s | score=%.3f",
                        guild_id,
                        score,
                    )
                    sink.activate(stream_id, position)
                    self._schedule_notification(guild_id, score)
            except Exception:
                log.exception("Yams inference failed | server=%s", guild_id)

    def _schedule_notification(self, guild_id: int, score: float) -> None:
        loop = self._loop
        if loop is None or loop.is_closed():
            return
        loop.call_soon_threadsafe(
            lambda: asyncio.create_task(self._send_notification(guild_id, score))
        )

    async def _send_notification(self, guild_id: int, score: float) -> None:
        channel_id = self._target_channels.get(guild_id)
        channel = self.bot.get_channel(channel_id) if channel_id else None
        if channel is None:
            log.warning(
                "Yams detected | server=%s | notification channel unavailable",
                guild_id,
            )
            return
        try:
            await channel.send("**Yams detected.** 👀")
        except Exception:
            log.exception("Could not send Yams notification | server=%s", guild_id)

    async def close(self) -> None:
        self._stop.set()
        try:
            self._queue.put_nowait(None)
        except queue.Full:
            pass
        worker = self._worker
        if worker and worker.is_alive():
            await asyncio.to_thread(worker.join, 3.0)
        self._worker = None
        self._models.clear()
        self._spare_model = None
