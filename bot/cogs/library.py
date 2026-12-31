from pathlib import Path

import discord
from discord import app_commands
from discord.ext import commands

from bot.permissions import interaction_has_permission


class Library(commands.GroupCog, group_name="library", group_description="Manage this server's music library"):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    async def _check_manager(self, interaction: discord.Interaction) -> bool:
        if interaction.guild is None:
            await interaction.response.send_message(
                "Use library commands inside a server.", ephemeral=True
            )
            return False
        if not await interaction_has_permission(interaction, "manage_data"):
            await interaction.response.send_message(
                "You need a configured data-management role to manage this server's library.",
                ephemeral=True,
            )
            return False
        configured = await self.bot.db.get_command_channel(interaction.guild.id)
        if configured is not None and interaction.channel_id != configured:
            channel = interaction.guild.get_channel(configured)
            where = channel.mention if channel else "the configured music channel"
            await interaction.response.send_message(
                f"Use library commands in {where}.", ephemeral=True
            )
            return False
        return True

    @app_commands.command(name="list", description="List tracks in this server's music library")
    async def list_tracks(self, interaction: discord.Interaction):
        if not await self._check_manager(interaction):
            return
        rows = await self.bot.db.list_tracks(interaction.guild_id, limit=25)
        if not rows:
            return await interaction.response.send_message(
                "This server's music library is empty.", ephemeral=True
            )
        lines = [
            f"**{i}.** {row['title']} — {(row['size_bytes'] / (1024 * 1024)):.1f} MiB"
            for i, row in enumerate(rows, 1)
        ]
        await interaction.response.send_message(
            "**Server music library**\n" + "\n".join(lines), ephemeral=True
        )

    @app_commands.command(name="info", description="Show this server's music storage usage")
    async def info(self, interaction: discord.Interaction):
        if not await self._check_manager(interaction):
            return
        from bot.config import DEFAULT_GUILD_STORAGE_LIMIT_MB

        used = await self.bot.db.get_used_storage(interaction.guild_id)
        count = await self.bot.db.count_tracks(interaction.guild_id)
        override = await self.bot.db.get_storage_limit(interaction.guild_id)
        limit = override if override is not None else DEFAULT_GUILD_STORAGE_LIMIT_MB
        await interaction.response.send_message(
            f"**Server music library**\nTracks: **{count}**\n"
            f"Storage: **{used / (1024 * 1024):.1f} / {limit:,} MiB**",
            ephemeral=True,
        )

    async def track_autocomplete(self, interaction: discord.Interaction, current: str):
        if interaction.guild_id is None:
            return []
        rows = await self.bot.db.search_tracks(interaction.guild_id, current, limit=25)
        return [
            app_commands.Choice(name=row["title"][:100], value=row["track_id"])
            for row in rows
        ]

    @app_commands.command(name="rename", description="Rename a track in this server's library")
    @app_commands.describe(track="Choose a track", title="New display title")
    @app_commands.autocomplete(track=track_autocomplete)
    async def rename(self, interaction: discord.Interaction, track: str, title: str):
        if not await self._check_manager(interaction):
            return
        title = title.strip()
        if not title:
            return await interaction.response.send_message(
                "The title must contain 1–180 characters.", ephemeral=True
            )
        changed = await self.bot.db.rename_track(interaction.guild_id, track, title)
        await interaction.response.send_message(
            "Track renamed." if changed else "Track not found in this server's library.",
            ephemeral=True,
        )

    @app_commands.command(name="delete", description="Delete a track and its MP3 from this server")
    @app_commands.describe(track="Choose a track to permanently delete")
    @app_commands.autocomplete(track=track_autocomplete)
    async def delete(self, interaction: discord.Interaction, track: str):
        if not await self._check_manager(interaction):
            return
        row = await self.bot.db.delete_track(interaction.guild_id, track)
        if row is None:
            return await interaction.response.send_message(
                "Track not found in this server's library.", ephemeral=True
            )
        try:
            Path(row["file_path"]).unlink(missing_ok=True)
        except OSError:
            # The database record is already removed; report filesystem failure.
            return await interaction.response.send_message(
                "The track record was deleted, but its audio file could not be removed. "
                "Check the bot's file permissions.", ephemeral=True
            )
        await interaction.response.send_message(
            f"Deleted **{row['title']}** and its audio file.", ephemeral=True
        )


async def setup(bot: commands.Bot):
    await bot.add_cog(Library(bot))
