"""Прежний путь исполнителя канала Telegram — тот же модуль, что `awgbot/bot/tg/exec.py`, а
не копия: импорт отсюда отдаёт его, и подмена атрибута по прежнему имени (`BRIDGE_S`,
`Bridge`, `hook_info`) доходит до моста.

Здесь же — порты модуля канала над прежним слоем и сборка модуля канала (`SvcPorts`,
`channel`, `prepare`): они строят модуль агента и пишут в хранилище гостя, а боту ни то, ни
другое импортировать нельзя. Модуль получает их именами при импорте прежнего пути — так их
находят прежние вызывающие (`rsvactions`, ленивые имена примесей резерва
`('awgbot.runtime.tgexec', 'prepare')`). Имена модуля канала и портов сборка берёт у модуля
в момент вызова, как прежде из своего пространства имён: подмена `tgexec.Telegram` или
`tgexec.SvcPorts` видна. Уйдёт вместе со сборкой процессов в `runtime/main`.
"""
from __future__ import annotations

import sys

from awgbot.agent.channels.telegram.model import PeerRef, Ready
from awgbot.agent.channels.telegram.ops import Telegram
import awgbot.bot.tg.exec as _same


class SvcPorts:
    """Порты модуля канала над прежним слоем: слово «отвечаю я» — `reserve_set_poll`,
    отметка гостю «ставь вебхук» — закладкой службы хоста."""

    def __init__(self, services) -> None:
        self.services = services

    def mine(self) -> None:
        self.services.reserve_set_poll("mine")

    def allow(self) -> None:
        from awgbot.infra import rsvzone
        rsvzone.guest_put("tg_take", "1")


def channel(executor, services) -> Telegram:
    """Модуль канала над исполнителем и прежним слоем."""
    return _same.Telegram(executor=executor, ports=_same.SvcPorts(services))


def prepare(services) -> Ready:
    """«Принимать можно» гостевому экземпляру на этом сервере — операцией модуля канала
    (бот резерва: в Telegram он за бота основы не ходит, исполнитель не нужен). Отказ
    закладки — `OSError` наверх, как прежде у каждого места. Имя второй стороны модулю
    здесь не нужно (гость у сервера один) и не читается: шаг не делает лишнего запроса
    к базе, которого не делал прежде."""
    return _same.Telegram(ports=_same.SvcPorts(services)).prepare(_same.PeerRef(name=""))


_same.Telegram, _same.PeerRef, _same.Ready = Telegram, PeerRef, Ready
_same.SvcPorts = SvcPorts
_same.channel = channel
_same.prepare = prepare
sys.modules[__name__] = _same
