"""serves.py — исполнение порта, который модуль gw.upd ставит нижнему.

Строится только над `Api`, который отдала `gw/upd/build.py` (над чужим объектом — `AssemblyError`).

- `Part` — порт `gw.channel.Part`: входящие `upd`, `upd_commit`, `upd_revert` (очередью обработки сессии); ответ
  `upd_ack` — очередью канала; `opened` — побудка долгой задачи довести команду (новый процесс, тот же номер).
  Полей `hello` и своего порта канала у части нет.
- `SweepGate` — порт `updates.SweepGate`: уборка снимка по обычному сроку — только при открытой сессии и выпуске
  сервера по приветствию не ниже установленного; чтение канала или установленной версии отказало — «не узнать»;
  иначе снимок уходит по дальнему пределу установщика (`updates`, `__prev_data_sweep --far`).
"""
from __future__ import annotations

from typing import Final, Mapping

from awgbot.agent.gw.channel import needs as channel_needs
from awgbot.agent.gw.channel.model import Server
from awgbot.agent.gw.upd import words
from awgbot.agent.gw.upd.api import Api
from awgbot.agent.gw.upd.ctx import Ctx
from awgbot.agent.gw.upd.ops import GwUpd
from awgbot.agent.gw.upd.store import MODULE
from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.kernel.wiring import AssemblyError
from awgbot.agent.updates.needs import Gate
from awgbot.common.version import numbers
from awgbot.proto.errors import ApiError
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

    def words(self) -> Mapping[Kind, channel_needs.Handler]:
        return {"upd": self._upd, "upd_commit": self._commit, "upd_revert": self._revert}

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


class SweepGate:
    def __init__(self, upd: Api) -> None:
        self._ctx: Final = _ctx(upd)

    def gate(self) -> Gate:
        ctx = self._ctx
        try:
            online = ctx.channel.state().online
            server = ctx.channel.server().version
            have = ctx.updates.installed().version
        except (HostRefused, ApiError):
            return "unknown"
        if not online:
            return "offline"
        srv, own = numbers(server or ""), numbers(have or "")
        if not srv or not own:
            return "unknown"
        # выпуск только для шлюзов (X.Y.Z.P) — той же линии, что сервер X.Y.Z: сравнение по линии, иначе
        # такой шлюз держал бы снимок бессрочно
        return "yes" if srv[:3] >= own[:3] else "behind"


__all__ = ["Part", "SweepGate"]
