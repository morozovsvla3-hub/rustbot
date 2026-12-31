import asyncio
import logging
from collections import deque
from dataclasses import dataclass
from pathlib import Path

import discord

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Track:
    track_id: str
    title: str
    file_path: Path
    requester_id: int


class GuildPlayer:
    """One independent playback queue per Discord server."""
    def __init__(self, bot: discord.Client, guild_id: int) -> None:
        self.bot = bot
        self.guild_id = guild_id
        self.queue: deque[Track] = deque()
        self.current: Track | None = None
        self.volume = 0.5
        self.lock = asyncio.Lock()
        self.text_channel_id: int | None = None

    @property
    def voice(self) -> discord.VoiceClient | None:
        guild = self.bot.get_guild(self.guild_id)
        return guild.voice_client if guild else None

    async def enqueue(self, track: Track, text_channel_id: int) -> int:
        async with self.lock:
            self.text_channel_id = text_channel_id
            self.queue.append(track)
            position = len(self.queue) + (1 if self.current else 0)
            if self.current is None:
                self._start_next_locked()
            return position

    def _start_next_locked(self) -> None:
        voice = self.voice
        if self.current is not None or not self.queue or voice is None or not voice.is_connected():
            return
        track = self.queue.popleft()
        if not track.file_path.is_file():
            log.error("Track file missing: %s", track.file_path)
            self.bot.loop.call_soon(asyncio.create_task, self._skip_missing())
            return

        self.current = track
        loop = self.bot.loop

        def after_playback(error: Exception | None) -> None:
            if error:
                log.error("Playback error in guild %s: %s", self.guild_id, error)
            loop.call_soon_threadsafe(lambda: asyncio.create_task(self._on_track_end()))

        try:
            # Diagnostic path: FFmpeg outputs raw PCM and discord.py's Opus
            # encoder converts it to the Opus frames sent to Discord.
            # This deliberately tests the library's encoder instead of
            # FFmpeg's direct Opus encoder.
            if not discord.opus.is_loaded():
                raise RuntimeError(
                    "discord.py cannot encode PCM because its Opus library is not loaded. "
                    "Install/provide libopus before using this playback path."
                )

            source = discord.PCMVolumeTransformer(
                discord.FFmpegPCMAudio(
                    str(track.file_path),
                    before_options="-nostdin",
                    options="-vn",
                ),
                volume=self.volume,
            )
            log.info(
                "Starting PCM playback for guild %s (Opus library loaded=%s): %s",
                self.guild_id, discord.opus.is_loaded(), track.file_path
            )
            voice.play(source, after=after_playback)
        except Exception:
            self.current = None
            log.exception("Could not start track in guild %s", self.guild_id)
            self.bot.loop.call_soon(asyncio.create_task, self._skip_missing())

    async def _skip_missing(self) -> None:
        async with self.lock:
            self._start_next_locked()

    async def _on_track_end(self) -> None:
        async with self.lock:
            self.current = None
            self._start_next_locked()

    async def skip(self) -> bool:
        voice = self.voice
        if voice and (voice.is_playing() or voice.is_paused()):
            voice.stop()  # after callback advances the queue
            return True
        return False

    async def stop(self) -> None:
        async with self.lock:
            self.queue.clear()
            self.current = None
            voice = self.voice
            if voice and (voice.is_playing() or voice.is_paused()):
                voice.stop()

    async def set_volume(self, value: float) -> None:
        self.volume = max(0.0, min(1.0, value))
        voice = self.voice
        if voice and isinstance(voice.source, discord.PCMVolumeTransformer):
            voice.source.volume = self.volume

    async def queue_snapshot(self) -> tuple[Track | None, list[Track]]:
        async with self.lock:
            return self.current, list(self.queue)


class MusicManager:
    def __init__(self, bot: discord.Client) -> None:
        self.bot = bot
        self.players: dict[int, GuildPlayer] = {}

    def get(self, guild_id: int) -> GuildPlayer:
        if guild_id not in self.players:
            self.players[guild_id] = GuildPlayer(self.bot, guild_id)
        return self.players[guild_id]

    async def close(self) -> None:
        for player in self.players.values():
            await player.stop()
            voice = player.voice
            if voice and voice.is_connected():
                await voice.disconnect(force=True)
