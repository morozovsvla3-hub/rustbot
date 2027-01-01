from __future__ import annotations

import asyncio
import logging
from pathlib import Path

import discord
from discord import app_commands
from discord.ext import commands, voice_recv

from bot.voice_receive import PerUserWaveSink

log = logging.getLogger(__name__)

TEST_RECORDING_SECONDS = 15


class VoiceReceiveTest(commands.Cog):
    """Admin-triggered, short voice receive test. Saves one WAV per speaker."""

    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot
        self.active: dict[int, tuple[PerUserWaveSink, asyncio.TimerHandle]] = {}

    async def cog_unload(self) -> None:
        for guild_id in list(self.active):
            self._stop_guild_test(guild_id)

    def _stop_guild_test(self, guild_id: int) -> bool:
        active = self.active.pop(guild_id, None)
        if active is None:
            return False

        sink, timer = active
        timer.cancel()
        guild = self.bot.get_guild(guild_id)
        voice = guild.voice_client if guild else None
        if isinstance(voice, voice_recv.VoiceRecvClient) and voice.is_listening():
            voice.stop_listening()
        else:
            sink.cleanup()
        return True

    @app_commands.command(
        name="listen_test",
        description="Record a 15-second voice receive test (server managers only)",
    )
    async def listen_test(self, interaction: discord.Interaction) -> None:
        if interaction.guild is None or interaction.guild_id is None:
            return await interaction.response.send_message(
                "This command must be used in a server.", ephemeral=True
            )
        if not isinstance(interaction.user, discord.Member) or not interaction.user.guild_permissions.manage_guild:
            return await interaction.response.send_message(
                "Only members with Manage Server can start a voice recording test.",
                ephemeral=True,
            )

        voice = interaction.guild.voice_client
        if not isinstance(voice, voice_recv.VoiceRecvClient) or not voice.is_connected():
            return await interaction.response.send_message(
                "I'm not connected with voice receiving enabled. Run `/join` first.",
                ephemeral=True,
            )
        if voice.is_listening() or interaction.guild_id in self.active:
            return await interaction.response.send_message(
                "A voice receive test is already running in this server.",
                ephemeral=True,
            )

        output_dir = Path(__file__).resolve().parents[2] / "data" / "voice_test" / str(interaction.guild_id)
        wake_cog = self.bot.get_cog("WakeWord")
        guild = interaction.guild
        voice_channel_id = voice.channel.id
        sink = PerUserWaveSink(
            output_dir,
            lambda user_id: wake_cog is not None
            and wake_cog.accepts_user(guild, voice_channel_id, user_id, recording=True),
        )
        loop = asyncio.get_running_loop()

        def finished(error: Exception | None) -> None:
            if error:
                log.error("Voice receive test failed in guild %s: %r", interaction.guild_id, error)
            loop.call_soon_threadsafe(self.active.pop, interaction.guild_id, None)

        # Notify the text channel before opening the audio receive stream.
        await interaction.response.send_message(
            f"**Voice receive test starting now.** Audio from people who enabled "
            f"`record_test` with `/voice_opt_in` in my voice "
            f"channel will be recorded for up to {TEST_RECORDING_SECONDS} seconds, with a "
            f"separate WAV file per speaker. The test stops automatically. Use "
            f"`/stop_listen_test` to stop early."
        )

        try:
            voice.listen(sink, after=finished)
        except (discord.ClientException, TypeError) as exc:
            sink.cleanup()
            await interaction.edit_original_response(
                content=f"Couldn't start receiving audio: `{type(exc).__name__}: {exc}`"
            )
            return

        timer = loop.call_later(TEST_RECORDING_SECONDS, self._stop_guild_test, interaction.guild_id)
        self.active[interaction.guild_id] = (sink, timer)

    @app_commands.command(
        name="stop_listen_test",
        description="Stop the active voice receive test (server managers only)",
    )
    async def stop_listen_test(self, interaction: discord.Interaction) -> None:
        if interaction.guild_id is None or interaction.guild is None:
            return await interaction.response.send_message(
                "This command must be used in a server.", ephemeral=True
            )
        if not isinstance(interaction.user, discord.Member) or not interaction.user.guild_permissions.manage_guild:
            return await interaction.response.send_message(
                "Only members with Manage Server can stop a voice recording test.",
                ephemeral=True,
            )

        stopped = self._stop_guild_test(interaction.guild_id)
        await interaction.response.send_message(
            "Voice receive test stopped." if stopped else "There isn't an active voice receive test.",
            ephemeral=True,
        )


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(VoiceReceiveTest(bot))
