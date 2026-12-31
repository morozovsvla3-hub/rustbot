import logging
import re
import uuid
from pathlib import Path, PurePosixPath

import discord
from discord import app_commands
from discord.ext import commands

from bot.config import DEFAULT_GUILD_STORAGE_LIMIT_MB, MAX_UPLOAD_BYTES
from bot.permissions import interaction_has_permission

log = logging.getLogger(__name__)
BASE_DIR = Path(__file__).resolve().parents[2]
MUSIC_DIR = BASE_DIR / "data" / "music"


def clean_title(filename: str) -> str:
    title = PurePosixPath(filename.replace("\\", "/")).stem
    title = re.sub(r"\s+", " ", title).strip()
    return title[:180] or "Untitled track"


class Uploads(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @app_commands.command(name="upload", description="Upload an MP3 directly to this server's music library")
    @app_commands.describe(file="Choose an MP3 file to add to this server (maximum 25 MiB)")
    async def upload(self, interaction: discord.Interaction, file: discord.Attachment):
        if interaction.guild is None:
            return await interaction.response.send_message("Upload an MP3 from inside the server you want it added to.", ephemeral=True)
        if not await interaction_has_permission(interaction, "manage_data"):
            return await interaction.response.send_message("You need a configured data-management role to upload music to this server.", ephemeral=True)
        configured_channel = await self.bot.db.get_command_channel(interaction.guild.id)
        if configured_channel is not None and interaction.channel_id != configured_channel:
            channel = interaction.guild.get_channel(configured_channel)
            where = channel.mention if channel else "the configured music channel"
            return await interaction.response.send_message(f"Use `/upload` in {where}.", ephemeral=True)

        original = PurePosixPath(file.filename.replace("\\", "/")).name
        if Path(original).suffix.lower() != ".mp3":
            return await interaction.response.send_message("Only `.mp3` files are accepted.", ephemeral=True)
        if file.size <= 0 or file.size > MAX_UPLOAD_BYTES:
            return await interaction.response.send_message("The MP3 must be between 1 byte and 25 MiB.", ephemeral=True)

        guild_id = interaction.guild.id
        override = await self.bot.db.get_storage_limit(guild_id)
        storage_limit_mb = override if override is not None else DEFAULT_GUILD_STORAGE_LIMIT_MB
        storage_limit_bytes = storage_limit_mb * 1024 * 1024
        used_bytes = await self.bot.db.get_used_storage(guild_id)
        if used_bytes + file.size > storage_limit_bytes:
            remaining = max(0, storage_limit_bytes - used_bytes) / (1024 * 1024)
            return await interaction.response.send_message(
                f"This server is out of music storage. It has **{remaining:.1f} MiB** remaining, "
                f"but this file is **{file.size / (1024 * 1024):.1f} MiB**. "
                "A server manager can increase the limit with `/setup`.",
                ephemeral=True,
            )

        await interaction.response.defer(ephemeral=True, thinking=True)
        guild_music_dir = MUSIC_DIR / str(guild_id)
        guild_music_dir.mkdir(parents=True, exist_ok=True)
        track_id = uuid.uuid4().hex
        stored_name = f"{track_id}.mp3"
        destination = guild_music_dir / stored_name

        try:
            await file.save(destination)
            actual_size = destination.stat().st_size
            # Recheck actual bytes after download, rather than trusting metadata alone.
            if actual_size <= 0 or actual_size > MAX_UPLOAD_BYTES:
                destination.unlink(missing_ok=True)
                return await interaction.followup.send("The downloaded file did not pass the size check and was not saved.", ephemeral=True)
            latest_used = await self.bot.db.get_used_storage(guild_id)
            if latest_used + actual_size > storage_limit_bytes:
                destination.unlink(missing_ok=True)
                return await interaction.followup.send("The server storage limit was reached while this upload was processing. Nothing was added.", ephemeral=True)
            await self.bot.db.add_track(
                track_id=track_id,
                guild_id=guild_id,
                owner_id=interaction.user.id,
                title=clean_title(original),
                filename=stored_name,
                file_path=str(destination.resolve()),
                size_bytes=actual_size,
            )
        except Exception:
            destination.unlink(missing_ok=True)
            log.exception("Failed to save upload from user %s for guild %s", interaction.user.id, guild_id)
            return await interaction.followup.send("Upload failed. Check the bot console for details and try again.", ephemeral=True)

        used_after = await self.bot.db.get_used_storage(guild_id)
        await interaction.followup.send(
            f"Added **{clean_title(original)}** to **{interaction.guild.name}**'s music library.\n"
            f"Storage: **{used_after / (1024 * 1024):.1f} / {storage_limit_mb:,} MiB** used.",
            ephemeral=True,
        )


async def setup(bot: commands.Bot):
    await bot.add_cog(Uploads(bot))
