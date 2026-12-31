import discord
from discord import app_commands
from discord.ext import commands

from bot.config import DEFAULT_GUILD_STORAGE_LIMIT_MB


class SetupPanel(discord.ui.View):
    def __init__(self, bot: commands.Bot, guild: discord.Guild):
        super().__init__(timeout=180)
        self.bot = bot
        self.guild = guild

    @discord.ui.button(label="Command channel", style=discord.ButtonStyle.secondary, emoji="📍")
    async def command_channel(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_message(
            "Choose the channel where music commands should be used:",
            view=ChannelPicker(self.bot, self.guild.id), ephemeral=True,
        )

    @discord.ui.button(label="Playback roles", style=discord.ButtonStyle.primary, emoji="🎵")
    async def playback_roles(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_message(
            "Choose the roles allowed to control playback. Selecting roles replaces the current list. Use Clear to allow everyone.",
            view=RolePicker(self.bot, self.guild.id, "playback"), ephemeral=True,
        )

    @discord.ui.button(label="Data roles", style=discord.ButtonStyle.primary, emoji="🗂️")
    async def data_roles(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_message(
            "Choose the roles allowed to upload, rename and delete tracks. Selecting roles replaces the current list.",
            view=RolePicker(self.bot, self.guild.id, "manage_data"), ephemeral=True,
        )

    @discord.ui.button(label="Storage limit", style=discord.ButtonStyle.secondary, emoji="💾")
    async def storage_limit(self, interaction: discord.Interaction, button: discord.ui.Button):
        override = await self.bot.db.get_storage_limit(self.guild.id)
        current = override if override is not None else DEFAULT_GUILD_STORAGE_LIMIT_MB
        await interaction.response.send_modal(StorageLimitModal(self.bot, self.guild.id, current))


class ChannelPicker(discord.ui.View):
    def __init__(self, bot: commands.Bot, guild_id: int):
        super().__init__(timeout=120)
        self.bot = bot
        self.guild_id = guild_id

    @discord.ui.select(
    cls=discord.ui.ChannelSelect,
    placeholder="Select the music command channel",
    channel_types=[discord.ChannelType.text],
    min_values=1,
    max_values=1
)
    async def select_channel(self, interaction: discord.Interaction, select: discord.ui.ChannelSelect):
        channel = select.values[0]
        await self.bot.db.set_command_channel(self.guild_id, channel.id)
        await interaction.response.send_message(f"Music commands are now restricted to {channel.mention}.", ephemeral=True)

    @discord.ui.button(label="Allow commands in any channel", style=discord.ButtonStyle.secondary)
    async def clear_channel(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.bot.db.set_command_channel(self.guild_id, None)
        await interaction.response.send_message("Music commands are allowed in any channel.", ephemeral=True)


class RolePicker(discord.ui.View):
    def __init__(self, bot: commands.Bot, guild_id: int, permission: str):
        super().__init__(timeout=120)
        self.bot = bot
        self.guild_id = guild_id
        self.permission = permission
        self.role_select = discord.ui.RoleSelect(
            placeholder="Select allowed roles (replaces current list)",
            min_values=1,
            max_values=25,
        )
        self.role_select.callback = self.save_roles
        self.add_item(self.role_select)

    async def save_roles(self, interaction: discord.Interaction):
        role_ids = [role.id for role in self.role_select.values]
        await self.bot.db.set_roles(self.guild_id, role_ids, self.permission)
        role_names = ", ".join(role.mention for role in self.role_select.values)
        label = "Playback" if self.permission == "playback" else "Data-management"
        await interaction.response.send_message(f"{label} roles updated: {role_names}", ephemeral=True)

    @discord.ui.button(label="Clear role restrictions", style=discord.ButtonStyle.danger)
    async def clear_roles(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.bot.db.set_roles(self.guild_id, [], self.permission)
        if self.permission == "playback":
            message = "Playback is now available to everyone (except where Discord channel permissions restrict it)."
        else:
            message = "Data management is now restricted to administrators and members with Manage Server."
        await interaction.response.send_message(message, ephemeral=True)


class StorageLimitModal(discord.ui.Modal, title="Server music storage limit"):
    limit = discord.ui.TextInput(
        label="Storage limit in MiB (0 = use bot default)",
        placeholder="For example: 500",
        min_length=1,
        max_length=7,
    )

    def __init__(self, bot: commands.Bot, guild_id: int, current: int):
        super().__init__()
        self.bot = bot
        self.guild_id = guild_id
        self.limit.default = str(current)

    async def on_submit(self, interaction: discord.Interaction):
        try:
            value = int(str(self.limit.value).strip())
        except ValueError:
            return await interaction.response.send_message("Enter a whole number of MiB.", ephemeral=True)
        if value < 0 or value > 1_000_000:
            return await interaction.response.send_message("Enter a value between 0 and 1,000,000 MiB.", ephemeral=True)
        await self.bot.db.set_storage_limit(self.guild_id, None if value == 0 else value)
        if value == 0:
            message = f"This server now uses the bot default of {DEFAULT_GUILD_STORAGE_LIMIT_MB} MiB."
        else:
            message = f"This server's music storage limit is now {value:,} MiB."
        await interaction.response.send_message(message, ephemeral=True)


class General(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @app_commands.command(name="help", description="Show music bot commands")
    async def help_command(self, interaction: discord.Interaction):
        await interaction.response.send_message(
            "**Playback:** `/join`, `/leave`, `/play`, `/pause`, `/resume`, `/skip`, `/stop`, `/queue`, `/nowplaying`, `/volume`\n"
            "**Library:** `/upload` (attach an MP3 in this server), `/library list`, `/library info`, `/library rename`, `/library delete`\n"
            "**Server settings:** `/setup` opens a button-based settings panel.\n\n"
            "Uploads happen directly in the server command — no DM upload session is needed.",
            ephemeral=True,
        )

    @commands.Cog.listener()
    async def on_app_command_error(self, interaction: discord.Interaction, error: app_commands.AppCommandError):
        if isinstance(error, app_commands.MissingPermissions):
            message = "You need the **Manage Server** permission to change bot setup."
        else:
            message = "Something went wrong while running that command. Check the bot console for details."
        if not interaction.response.is_done():
            await interaction.response.send_message(message, ephemeral=True)
        else:
            await interaction.followup.send(message, ephemeral=True)
        if not isinstance(error, app_commands.MissingPermissions):
            raise error


class Setup(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @app_commands.command(name="setup", description="Configure this server's music bot")
    @app_commands.checks.has_permissions(manage_guild=True)
    async def setup_panel(self, interaction: discord.Interaction):
        if interaction.guild is None:
            return await interaction.response.send_message("Use this command inside a server.", ephemeral=True)
        guild_id = interaction.guild.id
        channel_id = await self.bot.db.get_command_channel(guild_id)
        channel = interaction.guild.get_channel(channel_id) if channel_id else None
        playback_roles = await self.bot.db.get_role_ids(guild_id, "playback")
        data_roles = await self.bot.db.get_role_ids(guild_id, "manage_data")
        override = await self.bot.db.get_storage_limit(guild_id)
        storage_limit = override if override is not None else DEFAULT_GUILD_STORAGE_LIMIT_MB
        used = await self.bot.db.get_used_storage(guild_id)
        used_mib = used / (1024 * 1024)
        channel_text = channel.mention if channel else "Any channel"
        playback_text = f"{len(playback_roles)} role(s)" if playback_roles else "Everyone"
        data_text = f"{len(data_roles)} role(s)" if data_roles else "Administrators only"
        await interaction.response.send_message(
            f"**Music bot settings — {interaction.guild.name}**\n"
            f"Command channel: {channel_text}\n"
            f"Playback access: {playback_text}\n"
            f"Data management: {data_text}\n"
            f"Storage: {used_mib:.1f} / {storage_limit:,} MiB used\n\n"
            "Use the buttons below to change a setting. Only members with Manage Server can open this panel.",
            view=SetupPanel(self.bot, interaction.guild), ephemeral=True,
        )


async def setup(bot: commands.Bot):
    await bot.add_cog(General(bot))
    await bot.add_cog(Setup(bot))
