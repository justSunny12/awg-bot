"""serves.py — исполнение порта, который модуль gw.upd ставит нижнему.

Строится только над `Api`, который отдала `gw/upd/build.py` (над чужим объектом — `AssemblyError`).

- `Part` — порт `gw.channel.Part`: входящие `upd`, `upd_commit`, `upd_revert` (очередью обработки сессии); ответ
  `upd_ack` — очередью канала; `opened` — побудка долгой задачи довести команду (новый процесс, тот же номер).
  Полей `hello` и своего порта канала у части нет.
"""
from __future__ import annotations

from typing import Final, Mapping

from awgbot.agent.gw.channel import api as channel_api
from awgbot.agent.gw.channel.model import Server
from awgbot.agent.gw.upd import words
from awgbot.agent.gw.upd.api import Api
from awgbot.agent.gw.upd.ctx import Ctx
from awgbot.agent.gw.upd.ops import GwUpd
from awgbot.agent.gw.upd.store import MODULE
from awgbot.agent.kernel.wiring import AssemblyError
from awgbot.agent.wire.gwchan.kinds import Body, HelloPart, Json, Kind
from awgbot.proto.types import Port


def _ctx(api: Api) -> Ctx:
    if not isinstance(api, GwUpd):
        raise AssemblyError("исполнение порта gw.upd — только над модулем gw.upd этой сборки")
    return api._ctx                                      # общее исполнителя и исполнения порта — внутри пакета


class Part:
    def __init__(self, upd: Api) -> None:
        self._ctx: Final = _ctx(upd)

    def name(self) -> str:
        return MODULE

    def hello(self) -> Mapping[HelloPart, Json]:
        return {}

    def words(self) -> Mapping[Kind, channel_api.Handler]:
        return {"upd": self._upd, "upd_commit": self._commit, "upd_revert": self._revert}

    def urgent(self) -> frozenset[Kind]:
        return frozenset()

    def opened(self, server: Server) -> None:
        self._ctx.kick(resume=True)

    def closed(self) -> None:
        return None

    def port(self) -> Port | None:
        return None

    def _upd(self, body: Body) -> None:
        words.upd_in(self._ctx, body)

    def _commit(self, body: Body) -> None:
        words.commit_in(self._ctx, body)

    def _revert(self, body: Body) -> None:
        words.revert_in(self._ctx, body)


__all__ = ["Part"]
