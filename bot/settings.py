from .database import Database


class SettingsRepository:
    def __init__(self, db: Database) -> None:
        self.db = db

    async def set_command_channel(self, guild_id: int, channel_id: int) -> None:
        await self.db.set_command_channel(guild_id, channel_id)

    async def get_command_channel(self, guild_id: int) -> int | None:
        return await self.db.get_command_channel(guild_id)
