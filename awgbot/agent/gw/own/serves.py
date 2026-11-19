"""serves.py — исполнение порта, который модуль gw.own ставит нижнему.

Строится только над `Api`, который отдала `gw/own/build.py` (над чужим объектом — `AssemblyError`).

- `Part` — порт `gw.channel.Part`: исходящее `own_ev` (свои правки), входящее `own_set` (канон сервера), ответ
  `own_ack`, поле `hello.own_hash` (отпечаток применённого канона). Новая сессия — свои правки серверу целиком,
  уже уходившие тоже: прошлая сессия могла оборваться до разбора.
"""
from __future__ import annotations

from typing import Final, Mapping

from awgbot.agent.gw.channel import api as channel_api
from awgbot.agent.gw.channel.model import Server
from awgbot.agent.gw.own import apply, edits
from awgbot.agent.gw.own.api import Api
from awgbot.agent.gw.own.ctx import Ctx
from awgbot.agent.gw.own.ops import OwnLists
from awgbot.agent.gw.own.store import BASE, MODULE
from awgbot.agent.kernel.wiring import AssemblyError
from awgbot.agent.wire.gwchan.kinds import Body, HelloPart, Json, Kind
from awgbot.agent.wire.gwchan.link import clean_hex
from awgbot.proto.types import Port


def _ctx(api: Api) -> Ctx:
    if not isinstance(api, OwnLists):
        raise AssemblyError("исполнение порта gw.own — только над модулем gw.own этой сборки")
    return api._ctx                                      # общее исполнителя и исполнения порта — внутри пакета


class Part:
    def __init__(self, own: Api) -> None:
        self._ctx: Final = _ctx(own)

    def name(self) -> str:
        return MODULE

    def hello(self) -> Mapping[HelloPart, Json]:
        return {"own_hash": clean_hex(self._ctx.store.obj(BASE).get("hash"))}

    def words(self) -> Mapping[Kind, channel_api.Handler]:
        return {"own_set": self._own_set}

    def urgent(self) -> frozenset[Kind]:
        return frozenset()

    def opened(self, server: Server) -> None:
        edits.push(self._ctx)

    def closed(self) -> None:
        return None

    def port(self) -> Port | None:
        return None

    def _own_set(self, body: Body) -> None:
        apply.answer(self._ctx, apply.apply(self._ctx, body))


__all__ = ["Part"]
