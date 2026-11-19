"""serves.py — исполнение порта, который модуль gw.lan ставит нижнему.

Строится только над `Api`, который отдала `gw/lan/build.py` (над чужим объектом — `AssemblyError`).

- `Part` — порт `gw.channel.Part`: слова фидов локальной сети (`lists` — целиком, `lists_part` — частями,
  `lists_ok` — у шлюза уже то, что у сервера), ответ `lists_ack`, поле `hello.lists_hash` (отпечаток фидов,
  применённых из канала). Закрытие сессии — отметка «канал подтверждал фиды»: от неё отсчитывается запас, пока
  своя задача молчит.
"""
from __future__ import annotations

import logging
from typing import Final, Mapping

from awgbot.agent.gw.channel import api as channel_api
from awgbot.agent.gw.channel.model import Server
from awgbot.agent.gw.lan import feeds
from awgbot.agent.gw.lan.api import Api
from awgbot.agent.gw.lan.ctx import Ctx
from awgbot.agent.gw.lan.ops import Lan
from awgbot.agent.gw.lan.store import MODULE
from awgbot.agent.kernel.wiring import AssemblyError
from awgbot.agent.wire.gwchan.kinds import Body, HelloPart, Json, Kind
from awgbot.agent.wire.gwchan.link import clean_hex
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Port

log = logging.getLogger("awgbot.agent.gw.lan")


def _ctx(api: Api) -> Ctx:
    if not isinstance(api, Lan):
        raise AssemblyError("исполнение порта gw.lan — только над модулем gw.lan этой сборки")
    return api._ctx                                      # общее исполнителя и исполнения порта — внутри пакета


class Part:
    def __init__(self, lan: Api) -> None:
        self._ctx: Final = _ctx(lan)

    def name(self) -> str:
        return MODULE

    def hello(self) -> Mapping[HelloPart, Json]:
        return {"lists_hash": feeds.applied(self._ctx)}

    def words(self) -> Mapping[Kind, channel_api.Handler]:
        return {"lists": self._lists, "lists_part": self._part, "lists_ok": self._ok}

    def urgent(self) -> frozenset[Kind]:
        return frozenset()

    def opened(self, server: Server) -> None:
        return None

    def closed(self) -> None:
        feeds.touch(self._ctx)

    def port(self) -> Port | None:
        return None

    def _lists(self, body: Body) -> None:
        z = body.get("z")
        self._apply(clean_hex(body.get("hash")), z if isinstance(z, str) else "")

    def _part(self, body: Body) -> None:
        whole = feeds.collect(self._ctx, body)
        if whole is not None:
            self._apply(clean_hex(body.get("hash")), whole)

    def _ok(self, body: Body) -> None:
        feeds.touch(self._ctx, clean_hex(body.get("hash")))

    def _apply(self, digest: str, z: str) -> None:
        why = feeds.apply(self._ctx, digest, z)
        try:
            self._ctx.channel.send("lists_ack", feeds.ack(digest, why))
        except ApiError as e:
            log.warning("шлюз: ответ на фиды не ушёл: %s", e)


__all__ = ["Part"]
