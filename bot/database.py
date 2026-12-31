from pathlib import Path
import aiosqlite


class Database:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.connection: aiosqlite.Connection | None = None

    async def connect(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.connection = await aiosqlite.connect(self.path)
        self.connection.row_factory = aiosqlite.Row
        await self.connection.execute("PRAGMA journal_mode=WAL")
        await self.connection.execute("PRAGMA foreign_keys=ON")

        # If upgrading from the old personal-library schema, preserve that table
        # as an archive. There is deliberately no legacy-import feature.
        cursor = await self.connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='tracks'"
        )
        if await cursor.fetchone():
            cursor = await self.connection.execute("PRAGMA table_info(tracks)")
            columns = {row[1] for row in await cursor.fetchall()}
            if "guild_id" not in columns:
                cursor = await self.connection.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' AND name='personal_tracks_archive'"
                )
                if not await cursor.fetchone():
                    await self.connection.execute(
                        "ALTER TABLE tracks RENAME TO personal_tracks_archive"
                    )
                else:
                    # Avoid overwriting any earlier archive.
                    await self.connection.execute("DROP TABLE tracks")

        await self.connection.executescript("""
            CREATE TABLE IF NOT EXISTS guild_settings (
                guild_id INTEGER PRIMARY KEY,
                command_channel_id INTEGER,
                storage_limit_mb INTEGER
            );

            CREATE TABLE IF NOT EXISTS guild_roles (
                guild_id INTEGER NOT NULL,
                role_id INTEGER NOT NULL,
                permission TEXT NOT NULL CHECK(permission IN ('playback', 'manage_data')),
                PRIMARY KEY (guild_id, role_id, permission)
            );

            CREATE TABLE IF NOT EXISTS tracks (
                track_id TEXT PRIMARY KEY,
                guild_id INTEGER NOT NULL,
                owner_id INTEGER NOT NULL,
                title TEXT NOT NULL,
                filename TEXT NOT NULL,
                file_path TEXT NOT NULL,
                size_bytes INTEGER NOT NULL,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(guild_id, filename)
            );

            CREATE INDEX IF NOT EXISTS idx_tracks_guild_title
                ON tracks(guild_id, title COLLATE NOCASE);
            CREATE INDEX IF NOT EXISTS idx_guild_roles_permission
                ON guild_roles(guild_id, permission);
        """)

        # Add the storage setting to databases created by the previous version.
        cursor = await self.connection.execute("PRAGMA table_info(guild_settings)")
        settings_columns = {row[1] for row in await cursor.fetchall()}
        if "storage_limit_mb" not in settings_columns:
            await self.connection.execute(
                "ALTER TABLE guild_settings ADD COLUMN storage_limit_mb INTEGER"
            )
        await self.connection.commit()

    def _db(self) -> aiosqlite.Connection:
        if self.connection is None:
            raise RuntimeError("Database has not been connected")
        return self.connection

    async def close(self) -> None:
        if self.connection:
            await self.connection.close()
            self.connection = None

    async def set_command_channel(self, guild_id: int, channel_id: int) -> None:
        await self._db().execute(
            "INSERT INTO guild_settings(guild_id, command_channel_id) VALUES(?, ?) "
            "ON CONFLICT(guild_id) DO UPDATE SET command_channel_id=excluded.command_channel_id",
            (guild_id, channel_id),
        )
        await self._db().commit()

    async def get_command_channel(self, guild_id: int) -> int | None:
        cursor = await self._db().execute(
            "SELECT command_channel_id FROM guild_settings WHERE guild_id=?", (guild_id,)
        )
        row = await cursor.fetchone()
        return int(row[0]) if row and row[0] is not None else None

    async def set_storage_limit(self, guild_id: int, limit_mb: int | None) -> None:
        await self._db().execute(
            "INSERT INTO guild_settings(guild_id, storage_limit_mb) VALUES(?, ?) "
            "ON CONFLICT(guild_id) DO UPDATE SET storage_limit_mb=excluded.storage_limit_mb",
            (guild_id, limit_mb),
        )
        await self._db().commit()

    async def get_storage_limit(self, guild_id: int) -> int | None:
        cursor = await self._db().execute(
            "SELECT storage_limit_mb FROM guild_settings WHERE guild_id=?", (guild_id,)
        )
        row = await cursor.fetchone()
        return int(row[0]) if row and row[0] is not None else None

    async def add_role(self, guild_id: int, role_id: int, permission: str) -> None:
        await self._db().execute(
            "INSERT OR IGNORE INTO guild_roles(guild_id, role_id, permission) VALUES(?, ?, ?)",
            (guild_id, role_id, permission),
        )
        await self._db().commit()

    async def set_roles(self, guild_id: int, role_ids: list[int], permission: str) -> None:
        db = self._db()
        await db.execute(
            "DELETE FROM guild_roles WHERE guild_id=? AND permission=?", (guild_id, permission)
        )
        await db.executemany(
            "INSERT INTO guild_roles(guild_id, role_id, permission) VALUES(?, ?, ?)",
            [(guild_id, role_id, permission) for role_id in role_ids],
        )
        await db.commit()

    async def remove_role(self, guild_id: int, role_id: int, permission: str) -> bool:
        cursor = await self._db().execute(
            "DELETE FROM guild_roles WHERE guild_id=? AND role_id=? AND permission=?",
            (guild_id, role_id, permission),
        )
        await self._db().commit()
        return cursor.rowcount > 0

    async def get_role_ids(self, guild_id: int, permission: str) -> list[int]:
        cursor = await self._db().execute(
            "SELECT role_id FROM guild_roles WHERE guild_id=? AND permission=? ORDER BY role_id",
            (guild_id, permission),
        )
        return [int(row[0]) for row in await cursor.fetchall()]

    async def add_track(
        self, *, track_id: str, guild_id: int, owner_id: int, title: str,
        filename: str, file_path: str, size_bytes: int,
    ) -> None:
        await self._db().execute(
            "INSERT INTO tracks(track_id, guild_id, owner_id, title, filename, file_path, size_bytes) "
            "VALUES(?, ?, ?, ?, ?, ?, ?)",
            (track_id, guild_id, owner_id, title, filename, file_path, size_bytes),
        )
        await self._db().commit()

    async def get_track(self, track_id: str, guild_id: int):
        cursor = await self._db().execute(
            "SELECT * FROM tracks WHERE track_id=? AND guild_id=?", (track_id, guild_id)
        )
        return await cursor.fetchone()

    async def search_tracks(self, guild_id: int, query: str = "", limit: int = 25):
        cursor = await self._db().execute(
            "SELECT track_id, title FROM tracks WHERE guild_id=? AND title LIKE ? "
            "ORDER BY title COLLATE NOCASE LIMIT ?",
            (guild_id, f"%{query}%", limit),
        )
        return await cursor.fetchall()

    async def list_tracks(self, guild_id: int, limit: int = 25):
        cursor = await self._db().execute(
            "SELECT track_id, title, owner_id, file_path, size_bytes, created_at FROM tracks "
            "WHERE guild_id=? ORDER BY created_at DESC LIMIT ?", (guild_id, limit)
        )
        return await cursor.fetchall()

    async def count_tracks(self, guild_id: int) -> int:
        cursor = await self._db().execute(
            "SELECT COUNT(*) FROM tracks WHERE guild_id=?", (guild_id,)
        )
        row = await cursor.fetchone()
        return int(row[0])

    async def get_used_storage(self, guild_id: int) -> int:
        cursor = await self._db().execute(
            "SELECT COALESCE(SUM(size_bytes), 0) FROM tracks WHERE guild_id=?", (guild_id,)
        )
        row = await cursor.fetchone()
        return int(row[0])

    async def rename_track(self, guild_id: int, track_id: str, title: str) -> bool:
        cursor = await self._db().execute(
            "UPDATE tracks SET title=? WHERE guild_id=? AND track_id=?",
            (title, guild_id, track_id),
        )
        await self._db().commit()
        return cursor.rowcount > 0

    async def delete_track(self, guild_id: int, track_id: str):
        db = self._db()
        cursor = await db.execute(
            "SELECT * FROM tracks WHERE guild_id=? AND track_id=?", (guild_id, track_id)
        )
        row = await cursor.fetchone()
        if row is None:
            return None
        await db.execute(
            "DELETE FROM tracks WHERE guild_id=? AND track_id=?", (guild_id, track_id)
        )
        await db.commit()
        return row
