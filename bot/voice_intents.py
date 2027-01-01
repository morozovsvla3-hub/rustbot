from __future__ import annotations

import asyncio
import logging
from pathlib import Path

from bot.intent_recognition import IntentMatch, IntentRecognizer
from bot.permissions import member_has_permission

log = logging.getLogger(__name__)


async def report_test_match(guild, member, match: IntentMatch) -> None:
    print(f"Voice intent: {match.intent} (similarity {match.score:.3f}, test handler)", flush=True)


# Only explicit Python registrations can dispatch. These handlers report the
# classification without changing playback.
VOICE_INTENT_HANDLERS = {
    "pause": report_test_match,
    "resume": report_test_match,
    "skip": report_test_match,
    "stop": report_test_match,
    "volume_up": report_test_match,
    "volume_down": report_test_match,
}


class VoiceIntents:
    def __init__(self, bot, config_path: Path) -> None:
        self.bot = bot
        self.config_path = config_path
        self._loop = None
        self._task = None
        self._queue = asyncio.Queue(maxsize=8)
        self._closed = False

    async def start(self) -> None:
        try:
            recognizer = await asyncio.to_thread(IntentRecognizer.load, self.config_path)
        except Exception:
            log.exception("Voice intent recognition unavailable")
            return
        self._loop = asyncio.get_running_loop()
        self._task = asyncio.create_task(self._run(recognizer), name="voice-intents")
        log.info("Local voice intent recognition ready")

    def submit(self, guild_id: int, user_id: int, transcript: str) -> None:
        loop = self._loop
        if loop is not None and not self._closed:
            try:
                loop.call_soon_threadsafe(self._offer, guild_id, user_id, transcript)
            except RuntimeError:
                # Shutdown can close the loop while the Vosk worker delivers a result.
                if not loop.is_closed():
                    raise

    def _offer(self, guild_id: int, user_id: int, transcript: str) -> None:
        if self._closed or not transcript.strip():
            return
        context = self._context(guild_id, user_id)
        if context is None:
            return
        try:
            self._queue.put_nowait((guild_id, user_id, transcript, context))
        except asyncio.QueueFull:
            log.warning("Voice intent dropped because the classification queue is full")

    def _context(self, guild_id: int, user_id: int):
        guild = self.bot.get_guild(guild_id)
        cog = self.bot.get_cog("WakeWord")
        service = self.bot.wake_word
        if guild is None or cog is None or service is None:
            return None
        voice = guild.voice_client
        member = guild.get_member(user_id)
        sink = cog.active.get(guild_id)
        text_channel_id = service.target_channel(guild_id)
        if (voice is None or voice.channel is None or not voice.is_connected()
                or member is None or member.voice is None or member.voice.channel != voice.channel
                or sink is None or text_channel_id is None
                or not cog.accepts_user(guild, voice.channel.id, user_id)):
            return None
        return sink, cog.consent_record(guild_id, user_id), voice.channel.id, text_channel_id

    def _still_current(self, guild_id: int, user_id: int, context) -> bool:
        current = self._context(guild_id, user_id)
        return (current is not None and current[0] is context[0]
                and current[1] is context[1] and current[2:] == context[2:])

    async def _run(self, recognizer: IntentRecognizer) -> None:
        while True:
            guild_id, user_id, transcript, context = await self._queue.get()
            try:
                if not self._still_current(guild_id, user_id, context):
                    continue
                result = await asyncio.to_thread(recognizer.classify, transcript)
                if recognizer.config.debug:
                    scores = [(match.intent, round(match.score, 3), match.threshold)
                              for match in result.matches[:3]]
                    log.info("Voice intent candidates=%s margin=%s reason=%s elapsed_ms=%.1f",
                             scores, result.margin, result.reason, result.elapsed_ms)
                if result.accepted is not None:
                    await self._dispatch(guild_id, user_id, context, result.accepted)
            except Exception as exc:
                log.warning("Voice intent processing failed (%s)", type(exc).__name__)
            finally:
                self._queue.task_done()
                # Release the text before going back to the idle queue wait.
                del transcript

    async def _dispatch(self, guild_id: int, user_id: int, context, match: IntentMatch) -> None:
        handler = VOICE_INTENT_HANDLERS.get(match.intent)
        if handler is None or not self._still_current(guild_id, user_id, context):
            return
        guild = self.bot.get_guild(guild_id)
        member = guild.get_member(user_id)
        if not await member_has_permission(member, self.bot.db, "playback"):
            return
        configured = await self.bot.settings.get_command_channel(guild_id)
        if configured is not None and configured != context[3]:
            return
        if self._still_current(guild_id, user_id, context):
            await handler(guild, member, match)

    async def close(self) -> None:
        self._closed = True
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        while not self._queue.empty():
            self._queue.get_nowait()
            self._queue.task_done()
