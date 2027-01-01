import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from bot.intent_recognition import IntentMatch
from bot.voice_intents import VoiceIntents


class VoiceIntentDispatchTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.member = SimpleNamespace(id=2)
        self.guild = SimpleNamespace(get_member=Mock(return_value=self.member))
        self.settings = SimpleNamespace(get_command_channel=AsyncMock(return_value=4))
        bot = SimpleNamespace(get_guild=Mock(return_value=self.guild), db=object(), settings=self.settings)
        self.voice_intents = VoiceIntents(bot, Path("unused.json"))
        self.context = (object(), object(), 3, 4)
        self.voice_intents._context = Mock(return_value=self.context)
        self.match = IntentMatch("pause", 0.9, "пауза", 0.72)
        self.handler = AsyncMock()

    async def dispatch(self, allowed=True):
        with patch.dict("bot.voice_intents.VOICE_INTENT_HANDLERS", {"pause": self.handler}, clear=True):
            with patch("bot.voice_intents.member_has_permission", AsyncMock(return_value=allowed)):
                await self.voice_intents._dispatch(1, self.member.id, self.context, self.match)

    async def test_dispatches_registered_handler_to_authorized_member(self):
        await self.dispatch()
        self.handler.assert_awaited_once_with(self.guild, self.member, self.match)

    async def test_denied_role_does_not_dispatch(self):
        await self.dispatch(allowed=False)
        self.handler.assert_not_awaited()

    async def test_wrong_text_channel_does_not_dispatch(self):
        self.settings.get_command_channel.return_value = 5
        await self.dispatch()
        self.handler.assert_not_awaited()

    async def test_revoked_consent_during_permission_check_does_not_dispatch(self):
        self.voice_intents._context.side_effect = [self.context, None]
        await self.dispatch()
        self.handler.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()
