"""bot/agent — клиент агента в боте.

Обработчик берёт клиента из данных диспетчера (`agent`) и зовёт модули агента
этой сборки: `await agent.devices.list(profile, 0, 50)`; экрану из нескольких
ресурсов — одна пачка чтений: `await agent.batch(agent.users.get.call(p),
agent.traffic.month.call(p))`. Актор (`telegram:<номер>`) и ключ действия
ставятся из события сами (`ids`). Отказ агента — `ApiError` с кодом, агент не
ответил — `AgentDown`. Отказ, прошедший через клиента, помнит свою операцию (`op_of`):
по ней и причине бот находит слова для человека.
"""
from __future__ import annotations

from awgbot.bot.agent.client import AgentClient, AgentDown, Transport, down, modules_of
from awgbot.bot.agent.ids import Scope, actor_of, idem_of, scope
from awgbot.bot.agent.refusal import op_of
from awgbot.proto.client import Call
from awgbot.proto.errors import ApiError, RemoteError

__all__ = ["AgentClient", "AgentDown", "ApiError", "Call", "RemoteError", "Scope", "Transport", "actor_of", "down",
           "idem_of", "modules_of", "op_of", "scope"]
