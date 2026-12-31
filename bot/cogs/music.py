import asyncio
from pathlib import Path

import discord
from discord import app_commands
from discord.ext import commands, voice_recv

from bot.music import Track
from bot.permissions import interaction_has_permission


async def command_channel_check(interaction: discord.Interaction) -> bool:
    if interaction.guild is None:
        await interaction.response.send_message("This command must be used in a server.", ephemeral=True)
        return False
    if not await interaction_has_permission(interaction, "playback"):
        await interaction.response.send_message("You don't have a role that is allowed to control music playback.", ephemeral=True)
        return False

    settings = getattr(interaction.client, "settings", None)
    if settings is None:
        await interaction.response.send_message("The bot is still starting up. Try again in a moment.", ephemeral=True)
        return False
    configured = await settings.get_command_channel(interaction.guild.id)
    if configured is not None and interaction.channel_id != configured:
        channel = interaction.guild.get_channel(configured)
        where = channel.mention if channel else "the configured music channel"
        await interaction.response.send_message(f"Use music commands in {where}.", ephemeral=True)
        return False
    return True


class Music(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @app_commands.command(name="join", description="Join your voice channel")
    async def join(self, interaction: discord.Interaction) -> None:
        if not await command_channel_check(interaction):
            return
        await interaction.response.defer(ephemeral=True)
        if not isinstance(interaction.user, discord.Member) or not interaction.user.voice:
            await interaction.followup.send("Join a voice channel first.", ephemeral=True)
            return
        channel = interaction.user.voice.channel
        voice = interaction.guild.voice_client
        try:
            if voice and voice.is_connected():
                if voice.channel.id == channel.id:
                    await interaction.followup.send(f"I'm already connected to **{channel.name}**.", ephemeral=True)
                    return
                await voice.move_to(channel)
            else:
                await channel.connect(cls=voice_recv.VoiceRecvClient, timeout=60, reconnect=True)
            await interaction.followup.send(f"Connected to **{channel.name}**. You can now use `/play`.", ephemeral=True)
        except (discord.ClientException, discord.Forbidden, discord.HTTPException, asyncio.TimeoutError) as exc:
            await interaction.followup.send(f"I couldn't join that voice channel: `{type(exc).__name__}: {exc}`", ephemeral=True)

    @app_commands.command(name="leave", description="Leave the voice channel")
    async def leave(self, interaction: discord.Interaction) -> None:
        if not await command_channel_check(interaction):
            return
        voice = interaction.guild.voice_client
        if not voice:
            return await interaction.response.send_message("I'm not in a voice channel.", ephemeral=True)
        await self.bot.music.get(interaction.guild_id).stop()
        await voice.disconnect()
        await interaction.response.send_message("Disconnected.")

    async def _player_and_voice(self, interaction: discord.Interaction):
        if not await command_channel_check(interaction):
            return None
        if interaction.guild is None or interaction.guild_id is None:
            return None
        voice = interaction.guild.voice_client
        if voice is None or not voice.is_connected():
            await interaction.response.send_message("I'm not in a voice channel. Use `/join` first.", ephemeral=True)
            return None
        return self.bot.music.get(interaction.guild_id)

    async def track_autocomplete(self, interaction: discord.Interaction, current: str):
        if interaction.guild_id is None:
            return []
        rows = await self.bot.db.search_tracks(interaction.guild_id, current, limit=25)
        return [app_commands.Choice(name=row["title"][:100], value=row["track_id"]) for row in rows]

    @app_commands.command(name="play", description="Play a track from this server's music library")
    @app_commands.describe(track="Choose a track from this server's library")
    @app_commands.autocomplete(track=track_autocomplete)
    async def play(self, interaction: discord.Interaction, track: str) -> None:
        player = await self._player_and_voice(interaction)
        if player is None:
            return
        row = await self.bot.db.get_track(track, interaction.guild_id)
        if row is None:
            await interaction.response.send_message("That track isn't in this server's library. Use `/upload` in this server first.", ephemeral=True)
            return
        item = Track(row["track_id"], row["title"], Path(row["file_path"]), row["owner_id"])
        position = await player.enqueue(item, interaction.channel_id)
        await interaction.response.send_message(f"Queued **{item.title}** (position {position}).")

    @app_commands.command(name="pause", description="Pause the current track")
    async def pause(self, interaction: discord.Interaction) -> None:
        if not await command_channel_check(interaction): return
        voice = interaction.guild.voice_client
        if voice and voice.is_playing():
            voice.pause(); message = "Paused."
        else: message = "Nothing is currently playing."
        await interaction.response.send_message(message, ephemeral=True)

    @app_commands.command(name="resume", description="Resume playback")
    async def resume(self, interaction: discord.Interaction) -> None:
        if not await command_channel_check(interaction): return
        voice = interaction.guild.voice_client
        if voice and voice.is_paused():
            voice.resume(); message = "Resumed."
        else: message = "Playback isn't paused."
        await interaction.response.send_message(message, ephemeral=True)

    @app_commands.command(name="skip", description="Skip the current track")
    async def skip(self, interaction: discord.Interaction) -> None:
        if not await command_channel_check(interaction): return
        skipped = await self.bot.music.get(interaction.guild_id).skip()
        await interaction.response.send_message("Skipped." if skipped else "Nothing is playing.")

    @app_commands.command(name="stop", description="Stop playback and clear the queue")
    async def stop(self, interaction: discord.Interaction) -> None:
        if not await command_channel_check(interaction): return
        await self.bot.music.get(interaction.guild_id).stop()
        await interaction.response.send_message("Playback stopped and queue cleared.")

    @app_commands.command(name="queue", description="Show the current track and upcoming queue")
    async def queue(self, interaction: discord.Interaction) -> None:
        if not await command_channel_check(interaction): return
        current, upcoming = await self.bot.music.get(interaction.guild_id).queue_snapshot()
        lines = [f"**Now playing:** {current.title}" if current else "**Now playing:** Nothing"]
        lines.extend(f"{i}. {item.title}" for i, item in enumerate(upcoming[:15], 1))
        if not upcoming: lines.append("The queue is empty.")
        await interaction.response.send_message("\n".join(lines), ephemeral=True)

    @app_commands.command(name="nowplaying", description="Show the currently playing track")
    async def nowplaying(self, interaction: discord.Interaction) -> None:
        if not await command_channel_check(interaction): return
        current, _ = await self.bot.music.get(interaction.guild_id).queue_snapshot()
        await interaction.response.send_message(f"Now playing: **{current.title}**" if current else "Nothing is playing.", ephemeral=True)

    @app_commands.command(name="volume", description="Set playback volume (0–100)")
    @app_commands.describe(level="Volume percentage")
    async def volume(self, interaction: discord.Interaction, level: app_commands.Range[int, 0, 100]) -> None:
        if not await command_channel_check(interaction): return
        await self.bot.music.get(interaction.guild_id).set_volume(level / 100)
        await interaction.response.send_message(f"Volume set to **{level}%**.", ephemeral=True)


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(Music(bot))
