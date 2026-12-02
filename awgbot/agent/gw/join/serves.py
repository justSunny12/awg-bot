"""serves.py — исполнение портов, которые модуль gw.join ставит нижним.

Строится только над `Api`, который отдала `gw/join/build.py` (над чужим объектом — `AssemblyError`).

- `Part` — порт `gw.channel.Part`: поля `hello` сопряжения (`join`, `eph`, `host`), порт канала из токена на время
  сопряжения, слова сессии сопряжения (`join_eph`, `join_wrong`, `join_refused`, `join_ok`) и `join_done_ok`;
  исходящие `join_done`, `installed`, `claim` — из `opened` (после очереди и снимка).
- `JoinSide` — порт `gw.rekey.JoinSide`: конфиг новых ключей из ящика `link_next.box` под ключом сопряжения;
  `fixed()` — постоянные ключи закреплены (фаза `keyed`).
"""
from __future__ import annotations

from typing import Final, Mapping

from awgbot.agent.gw.channel import needs as channel_needs
from awgbot.agent.gw.channel.model import Server
from awgbot.agent.gw.join import finish, session
from awgbot.agent.gw.join.api import Api
from awgbot.agent.gw.join.ctx import Ctx
from awgbot.agent.gw.join.model import OPEN
from awgbot.agent.gw.join.ops import GwJoin
from awgbot.agent.gw.join.store import MODULE
from awgbot.agent.gw.rekey.model import Box
from awgbot.agent.kernel.wiring import AssemblyError
from awgbot.agent.wire.gwchan.doc import LinkConf
from awgbot.agent.wire.gwchan.kinds import Body, HelloPart, Json, Kind
from awgbot.proto.types import Port


def _ctx(api: Api) -> Ctx:
    if not isinstance(api, GwJoin):
        raise AssemblyError("исполнение порта gw.join — только над модулем gw.join этой сборки")
    return api._ctx                                      # общее исполнителя и исполнения порта — внутри пакета


class Part:
    def __init__(self, join: Api) -> None:
        self._ctx: Final = _ctx(join)

    def name(self) -> str:
        return MODULE

    def hello(self) -> Mapping[HelloPart, Json]:
        return session.hello(self._ctx)

    def words(self) -> Mapping[Kind, channel_needs.Handler]:
        return {"join_eph": self._eph, "join_wrong": self._wrong, "join_refused": self._refused, "join_ok": self._ok,
                "join_done_ok": self._done_ok}

    def opened(self, server: Server) -> None:
        finish.opened(self._ctx)

    def closed(self) -> None:
        return None

    def port(self) -> Port | None:
        """Порт канала из токена — пока сопряжение не доведено (юнит обвязки ещё прежний или его нет)."""
        st = self._ctx.store.join()
        port = st.get("channel_port")
        if st.get("phase") not in OPEN or not isinstance(port, int) or isinstance(port, bool) or port <= 0:
            return None
        return Port(port)

    def _eph(self, body: Body) -> None:
        session.eph_in(self._ctx, body)

    def _wrong(self, body: Body) -> None:
        session.wrong_in(self._ctx, body)

    def _refused(self, body: Body) -> None:
        session.refused_in(self._ctx, body)

    def _ok(self, body: Body) -> None:
        session.ok_in(self._ctx, body)

    def _done_ok(self, body: Body) -> None:
        session.done_ok(self._ctx, body)


class JoinSide:
    def __init__(self, join: Api) -> None:
        self._ctx: Final = _ctx(join)

    def open(self, box: Box) -> LinkConf | None:
        return session.open_box(self._ctx, box)

    def fixed(self) -> None:
        session.fixed(self._ctx)


__all__ = ["JoinSide", "Part"]
