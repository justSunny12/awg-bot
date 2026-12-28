"""serves.py — исполнение портов, которые модуль gw.rekey ставит нижним.

Строится только над `Api`, который отдала `gw/rekey/build.py` (над чужим объектом — `AssemblyError`).

- `Part` — порт `gw.channel.Part`: входящие `link_next`, `link_go`, `link_cancel` (очередью обработки сессии, по
  порядку прихода); исходящие `link_ack`, `link_done`; фиксация — в `opened` (первое подписанное слово сервера в
  новой обычной сессии). Полей `hello` и своего порта канала у части нет. После каждого слова, чем бы оно ни
  кончилось, — `Tick.follow`: осталась запись перехода — её ведёт такт.
"""
from __future__ import annotations

from typing import Callable, Final, Mapping

from awgbot.agent.gw.channel import needs as channel_needs
from awgbot.agent.gw.channel.model import Server
from awgbot.agent.gw.rekey import flow, search
from awgbot.agent.gw.rekey.api import Api
from awgbot.agent.gw.rekey.ops import GwRekey
from awgbot.agent.gw.rekey.store import MODULE
from awgbot.agent.kernel.wiring import AssemblyError
from awgbot.agent.wire.gwchan.kinds import Body, HelloPart, Json, Kind
from awgbot.proto.types import Port


def _own(api: Api) -> GwRekey:
    if not isinstance(api, GwRekey):
        raise AssemblyError("исполнение порта gw.rekey — только над модулем gw.rekey этой сборки")
    return api


class Part:
    def __init__(self, rekey: Api) -> None:
        own = _own(rekey)
        self._ctx: Final = own._ctx                      # общее исполнителя и исполнения порта — внутри пакета
        self._tick: Final = own._tick

    def name(self) -> str:
        return MODULE

    def hello(self) -> Mapping[HelloPart, Json]:
        return {}

    def words(self) -> Mapping[Kind, channel_needs.Handler]:
        return {"link_next": self._next, "link_go": self._go, "link_cancel": self._cancel}

    def opened(self, server: Server) -> None:
        self._led(lambda: search.answered(self._ctx))

    def closed(self) -> None:
        return None

    def port(self) -> Port | None:
        return None

    def _next(self, body: Body) -> None:
        self._led(lambda: flow.next_in(self._ctx, body))

    def _go(self, body: Body) -> None:
        self._led(lambda: flow.go(self._ctx, body))

    def _cancel(self, body: Body) -> None:
        self._led(lambda: flow.cancel(self._ctx, body))

    def _led(self, word: Callable[[], None]) -> None:
        try:
            word()
        finally:                                         # слово упало после записи перехода — вести её всё равно такту
            self._tick.follow()


__all__ = ["Part"]
