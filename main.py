import logging
import pathlib
import os
from pathlib import Path

import discord

opus_path = pathlib.Path(discord.__file__).parent / "bin" / "libopus-0.x64.dll"
discord.opus.load_opus(str(opus_path))
print("Opus loaded:", discord.opus.is_loaded())
from discord.ext import commands
from dotenv import load_dotenv

from bot.database import Database
from bot.config import SPEECH_MODEL_PATH, SPEECH_PRINT_TRANSCRIPTS
from bot.music import MusicManager
from bot.settings import SettingsRepository
from bot.speech_recognition import SpeechRecognitionService
from bot.voice_intents import VoiceIntents
from bot.wake_word import WakeWordService

BASE_DIR = Path(__file__).resolve().parent


logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
)


class MusicBot(commands.Bot):
    def __init__(self) -> None:
        intents = discord.Intents.default()
        super().__init__(command_prefix=commands.when_mentioned, intents=intents)
        self.db = Database(BASE_DIR / "data" / "bot.sqlite3")
        self.settings: SettingsRepository | None = None
        self.music: MusicManager | None = None
        self.wake_word: WakeWordService | None = None
        self.voice_intents = VoiceIntents(self, BASE_DIR / "intents.json")
        self.speech = SpeechRecognitionService(BASE_DIR / SPEECH_MODEL_PATH, self.handle_transcript)

    def handle_transcript(self, guild_id: int, user_id: int, transcript: str) -> None:
        if SPEECH_PRINT_TRANSCRIPTS:
            print(f"Vosk transcript: {transcript}", flush=True)
        self.voice_intents.submit(guild_id, user_id, transcript)

    async def setup_hook(self) -> None:
        await self.db.connect()
        self.settings = SettingsRepository(self.db)
        self.music = MusicManager(self)
        await self.voice_intents.start()
        await self.speech.start()
        self.wake_word = WakeWordService(self, BASE_DIR / "models" / "yahms.onnx")
        if not await self.wake_word.start():
            logging.error("Wake-word detection is unavailable; music and voice receive remain enabled")

        await self.load_extension("bot.cogs.general")
        await self.load_extension("bot.cogs.music")
        await self.load_extension("bot.cogs.uploads")
        await self.load_extension("bot.cogs.library")
        await self.load_extension("bot.cogs.voice_test")
        await self.load_extension("bot.cogs.wake_word")

        # Global slash-command sync. During development, consider guild-only sync
        # for instant updates; global commands can take time to propagate.
        synced = await self.tree.sync()
        logging.info("Synced %d application commands", len(synced))

    async def close(self) -> None:
        await self.voice_intents.close()
        await self.speech.close()
        if self.wake_word:
            await self.wake_word.close()
        if self.music:
            await self.music.close()
        await self.db.close()
        await super().close()


async def main() -> None:
    load_dotenv(Path.home() / "secrets" / ".env")
    token = os.getenv("DISCORD_TOKEN")
    if not token:
        raise RuntimeError("DISCORD_TOKEN is missing. Add it to your .env file.")

    async with MusicBot() as bot:
        await bot.start(token)


if __name__ == "__main__":
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    )
    import asyncio
    asyncio.run(main())
