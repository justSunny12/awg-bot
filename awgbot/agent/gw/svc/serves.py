"""serves.py — исполнение порта, который модуль gw.svc ставит нижнему.

Строится только над `Api`, который отдала `gw/svc/build.py` (над чужим объектом — `AssemblyError`).

- `Part` — порт `gw.channel.Part`: исходящее `svc` (свои серверы SMB — целиком в начале сессии, дальше при
  изменении), входящее `peer_svc` (записи соседних сетей), ответ `peer_svc_ack`, поле `hello.svc_hash` (отпечаток
  применённых записей соседей).
"""
from __future__ import annotations

from typing import Final, Mapping

from awgbot.agent.gw.channel import api as channel_api
from awgbot.agent.gw.channel.model import Server
from awgbot.agent.gw.svc import peers, scan
from awgbot.agent.gw.svc.api import Api
from awgbot.agent.gw.svc.ctx import Ctx
from awgbot.agent.gw.svc.ops import Services
from awgbot.agent.gw.svc.store import MODULE, PEER
from awgbot.agent.kernel.wiring import AssemblyError
from awgbot.agent.wire.gwchan.kinds import Body, HelloPart, Json, Kind
from awgbot.agent.wire.gwchan.link import clean_hex
from awgbot.proto.types import Port


def _ctx(api: Api) -> Ctx:
    if not isinstance(api, Services):
        raise AssemblyError("исполнение порта gw.svc — только над модулем gw.svc этой сборки")
    return api._ctx                                      # общее исполнителя и исполнения порта — внутри пакета


class Part:
    def __init__(self, svc: Api) -> None:
        self._ctx: Final = _ctx(svc)

    def name(self) -> str:
        return MODULE

    def hello(self) -> Mapping[HelloPart, Json]:
        return {"svc_hash": clean_hex(self._ctx.store.obj(PEER).get("hash"))}

    def words(self) -> Mapping[Kind, channel_api.Handler]:
        return {"peer_svc": self._peer_svc}

    def urgent(self) -> frozenset[Kind]:
        return frozenset()

    def opened(self, server: Server) -> None:
        scan.push(self._ctx)

    def closed(self) -> None:
        return None

    def port(self) -> Port | None:
        return None

    def _peer_svc(self, body: Body) -> None:
        peers.answer(self._ctx, peers.apply(self._ctx, clean_hex(body.get("hash")), body.get("items")))


__all__ = ["Part"]
