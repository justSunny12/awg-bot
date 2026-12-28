"""Чтения, которые бот делает от своего имени на привете агента, — над настоящей ролью сервера: правила доступа у
подставного агента нет, и отказ `denied` там не виден.

Цена ошибки: агент отказывает боту в перечне шлюзов или в ответе, развёрнут ли доступ через них, отказ уходит в журнал, а вкладки «🛰» в панели нет никогда.
"""
from __future__ import annotations

from awgbot.bot import main as bot_main
from awgbot.bot import zone
from awgbot.agent.settings import api as settings_api
from awgbot.agent.routing import api as routing_api
from awgbot.agent.slots import api as slots_api
from awgbot.bot.agent import SELF, acting
from tests5.bot.screens.kit.shots import stand


async def test_the_agent_answers_the_bot_itself_what_it_asks_on_every_hello(tmp_path, monkeypatch, sockdir, caplog):
    async with stand(tmp_path, monkeypatch, sockdir) as s:
        with acting(SELF):
            assert await s.bot.link.of(slots_api.Api, "slots").list() == []
            assert not (await s.bot.link.of(routing_api.Api, "routing").engine()).provisioned
        caplog.clear()
        await bot_main._gateways(s.bot.link, s.bot.db)
        assert await zone.pull(s.bot.link.of(settings_api.Api, "settings"), s.bot.db) is not None
        assert not [r for r in caplog.records if r.name.startswith("awgbot.bot")], caplog.text
