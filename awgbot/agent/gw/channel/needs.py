"""needs.py — порты модуля gw.channel: что он ждёт от других модулей.

Исполнение каждого порта названо в его докстроке; привязка `Bind` — в сборке.
"""
from __future__ import annotations

from typing import Callable, Mapping, Protocol

from awgbot.agent.gw.channel.model import Server
from awgbot.agent.wire.gwchan.kinds import Body, HelloPart, Json, Kind
from awgbot.proto.types import Port


Handler = Callable[[Body], None]


class Part(Protocol):
    """Часть шлюза со словами канала. Исполняют `serves.py` модулей выше канала: `gw.lan`, `gw.own`, `gw.svc`,
    `gw.rekey`, `gw.join`, `gw.cfg`, `gw.keep`, `gw.upd`, и части без своего модуля — `gw.notes` (уведомления
    серверу), `gw.calls` (вызовы агента); сборка отдаёт каналу перечень в порядке слоёв. Порт, а не
    событие: слова — провод, а не уведомления, и ответ части (`hello`, порт сессии сопряжения) нужен каналу сразу."""

    def name(self) -> str:
        """Имя части — модуль-владелец («gw.cfg»)."""

    def hello(self) -> Mapping[HelloPart, Json]:
        """Поля `hello` этой части (отпечатки применённого, копия настроек, сопряжение)."""

    def words(self) -> Mapping[Kind, Handler]:
        """Какие входящие слова разбирает часть."""

    def opened(self, server: Server) -> None:
        """Первое подписанное слово сервера в новой сессии (`role`). Часть может тут же отправить своё первое слово
        (`send`)."""

    def closed(self) -> None:
        """Сессия кончилась."""

    def port(self) -> Port | None:
        """Порт канала на время своей сессии (сопряжение: порт из токена); обычно `None`."""
