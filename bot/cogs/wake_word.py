from __future__ import annotations

import logging

import discord
from discord import app_commands
from discord.ext import commands, voice_recv

from bot.voice_receive import WakeWordSink

log = logging.getLogger(__name__)


class WakeWord(commands.Cog):
    """Explicitly start/stop continuous local wake-word detection per server."""

    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot
        self.active: dict[int, WakeWordSink] = {}

    async def cog_unload(self) -> None:
        for guild_id in list(self.active):
            guild = self.bot.get_guild(guild_id)
            voice = guild.voice_client if guild else None
            if isinstance(voice, voice_recv.VoiceRecvClient) and voice.is_listening():
                voice.stop_listening()
        self.active.clear()

    @app_commands.command(
        name="wake_start",
        description="Continuously listen for the Yams wake word (Manage Server)",
    )
    async def wake_start(self, interaction: discord.Interaction) -> None:
        if interaction.guild is None or interaction.guild_id is None:
            return await interaction.response.send_message(
                "This command must be used in a server.", ephemeral=True
            )
        if not isinstance(interaction.user, discord.Member) or not interaction.user.guild_permissions.manage_guild:
            return await interaction.response.send_message(
                "Only members with Manage Server can enable wake-word listening.",
                ephemeral=True,
            )

        voice = interaction.guild.voice_client
        if not isinstance(voice, voice_recv.VoiceRecvClient) or not voice.is_connected():
            return await interaction.response.send_message(
                "I'm not in a voice channel. Run `/join` first.", ephemeral=True
            )
        # A manual /leave can stop the receiver without going through /wake_stop.
        # Clean up that stale entry so wake listening can be started again.
        stale_sink = self.active.get(interaction.guild_id)
        if stale_sink is not None and not voice.is_listening():
            self.active.pop(interaction.guild_id, None)
            stale_sink.cleanup()
            self.bot.wake_word.clear_target_channel(interaction.guild_id)
        if interaction.guild_id in self.active or voice.is_listening():
            return await interaction.response.send_message(
                "I'm already receiving audio in this server. Stop the current listener first.",
                ephemeral=True,
            )

        service = getattr(self.bot, "wake_word", None)
        if service is None or not service.ready:
            error = getattr(service, "startup_error", None)
            detail = f" `{type(error).__name__}: {error}`" if error else ""
            return await interaction.response.send_message(
                "The Yams model isn't ready. Check the bot console and its dependencies." + detail,
                ephemeral=True,
            )

        channel = interaction.channel
        if channel is None or not hasattr(channel, "send"):
            return await interaction.response.send_message(
                "I can't send wake-word notifications to this channel.", ephemeral=True
            )

        sink = WakeWordSink(interaction.guild_id, service)
        try:
            voice.listen(sink)
        except (discord.ClientException, TypeError) as exc:
            sink.cleanup()
            return await interaction.response.send_message(
                f"Couldn't start wake-word listening: `{type(exc).__name__}: {exc}`",
                ephemeral=True,
            )

        self.active[interaction.guild_id] = sink
        service.set_target_channel(interaction.guild_id, interaction.channel_id)
        await interaction.response.send_message(
            f"**Yams listening is on** in **{voice.channel.name}**. I'll post here when I hear the wake word. "
            "Audio is processed locally and isn't saved. Use `/wake_stop` to turn it off."
        )
        log.info("Yams wake-word listening started in guild %s", interaction.guild_id)

    @app_commands.command(
        name="wake_stop",
        description="Stop continuous Yams wake-word listening (Manage Server)",
    )
    async def wake_stop(self, interaction: discord.Interaction) -> None:
        if interaction.guild is None or interaction.guild_id is None:
            return await interaction.response.send_message(
                "This command must be used in a server.", ephemeral=True
            )
        if not isinstance(interaction.user, discord.Member) or not interaction.user.guild_permissions.manage_guild:
            return await interaction.response.send_message(
                "Only members with Manage Server can stop wake-word listening.",
                ephemeral=True,
            )

        sink = self.active.pop(interaction.guild_id, None)
        voice = interaction.guild.voice_client
        if sink is None:
            return await interaction.response.send_message(
                "Yams listening isn't running in this server.", ephemeral=True
            )
        if isinstance(voice, voice_recv.VoiceRecvClient) and voice.is_listening():
            voice.stop_listening()
        else:
            sink.cleanup()
        self.bot.wake_word.clear_target_channel(interaction.guild_id)
        await interaction.response.send_message("Yams listening is off.", ephemeral=True)
        log.info("Yams wake-word listening stopped in guild %s", interaction.guild_id)


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(WakeWord(bot))
