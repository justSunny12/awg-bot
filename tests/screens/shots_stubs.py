"""Снимки заглушек: агент не ответил (пользователь, администратор, «🔄 Повторить») и
служба хоста не ответила агенту на действие (всплывашка).

Агент в процессе снимка не молчит сам: построитель подменяет сборщик экрана так, что он
падает тем же `AgentDown`, каким клиент агента отвечает на отказ транспорта, — снимок видит
путь от отказа до заглушки через настоящий диспетчер роли. Отказ службы хоста — отказ
агента `unavailable{via: core}`, пришедший через клиента (с пометкой операции).
"""
from __future__ import annotations

from awgbot.bot.agent.client import AgentDown
from awgbot.bot.agent.refusal import tag
from awgbot.bot.callbacks import BlockCB, RetryCB
from awgbot.proto.errors import RemoteError
from tests.screens.base import Shot, owner
from tests.screens.shots_admin_common import PHONE, _people


def _silent() -> AgentDown:
    """Отказ транспорта: соединения с агентом нет."""
    return AgentDown(RemoteError("unavailable", {"why": "connect"}, via="agent"))


def _admin_main_down(times: int):
    """Админ; первые `times` сборок главной — агент не ответил, дальше — как обычно."""
    def build(services, mp):
        from awgbot.bot.handlers.admin import panel
        who = _people(services)
        real, left = panel._panel_parts, [times]

        async def parts(svc):
            if left[0] > 0:
                left[0] -= 1
                raise _silent()
            return await real(svc)
        mp.setattr(panel, "_panel_parts", parts)
        return who
    return build


def _client_main_down(services, mp):
    """Пользователь «Вася»; главная — агент не ответил."""
    from awgbot.bot.handlers import client as ch
    from awgbot.bot.handlers.client import main
    who = owner(services)

    async def parts(*args, **kwargs):
        raise _silent()
    mp.setattr(ch, "main_payload", parts)              # реестр экранов
    mp.setattr(main, "main_payload", parts)            # /start пользователя
    return who


def _core_down(services):
    """Блокировка устройства: агент не достучался до службы хоста."""
    who = _people(services)

    def refuse(*args, **kwargs):
        raise tag(RemoteError("unavailable", {"via": "core", "code": "unavailable", "why": "connect"}, via="agent"),
                  "blocks.device_block")
    services.block_device_manual = refuse
    return who


ADMIN = [
    Shot("adm.stub.agent", role="admin", start="", data=_admin_main_down(9),
         title="агент не отвечает: заглушка администратора новым сообщением, «🔄 Повторить» главной"),
    Shot("adm.stub.agent.again", role="admin", steps=[("start", ""), ("press", RetryCB(kind="main"))],
         data=_admin_main_down(9), title="«🔄 Повторить», агент всё ещё молчит: всплывашка, заглушка на месте"),
    Shot("adm.stub.agent.back", role="admin", steps=[("start", ""), ("press", RetryCB(kind="main"))],
         data=_admin_main_down(1), title="«🔄 Повторить», агент ответил: главная на месте заглушки"),
    Shot("adm.stub.core", role="admin",
         press=[BlockCB(target="dev", action="block", ref=PHONE, kind="notified")], data=_core_down,
         title="служба хоста не отвечает: действие не применено — всплывашка"),
]

CLIENT = [
    Shot("cl.stub.agent", role="client", start="", data=_client_main_down,
         title="агент не отвечает: одна строка пользователю, без кнопок"),
]

SHOTS = [*ADMIN, *CLIENT]
