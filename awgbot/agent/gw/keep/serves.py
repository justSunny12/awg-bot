"""serves.py — исполнение портов, которые модуль gw.keep ставит нижним.

Строятся только над `Api`, который отдала `gw/keep/build.py` (над чужим объектом — `AssemblyError`).

- `Part` — порт `gw.channel.Part`: поля привета `keep_hash`, `keep_new` (в сопряжении — нет); входящие `keep_ok`
  (сервер подтвердил отпечаток; первый ответ сессии — своё, если разошлось), `keep_none` (у сервера настроек нет
  или их не переносят — счёт месяца линка из ответа, затем своё сразу), `keep_back` (блок с сервера: применить молча или оставить своё); исходящее
  `keep`.
"""
from __future__ import annotations

import logging
from typing import Final, Mapping

from awgbot.agent.gw.channel import needs as channel_needs
from awgbot.agent.gw.channel.model import Server
from awgbot.agent.gw.keep import back, block, send
from awgbot.agent.gw.keep.api import Api
from awgbot.agent.gw.keep.ctx import Ctx
from awgbot.agent.gw.keep.ops import Keep
from awgbot.agent.gw.keep.store import MODULE
from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.kernel.wiring import AssemblyError
from awgbot.agent.wire.gwchan.kinds import Body, HelloPart, Json, Kind
from awgbot.agent.wire.gwchan.link import clean_hex
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Port

log = logging.getLogger("awgbot.agent.gw.keep")


def _ctx(api: Api) -> Ctx:
    if not isinstance(api, Keep):
        raise AssemblyError("исполнение порта gw.keep — только над модулем gw.keep этой сборки")
    return api._ctx                                      # общее исполнителя и исполнения порта — внутри пакета


class Part:
    def __init__(self, keep: Api) -> None:
        self._ctx: Final = _ctx(keep)

    def name(self) -> str:
        return MODULE

    def hello(self) -> Mapping[HelloPart, Json]:
        self._ctx.ready = False                          # новая сессия: своё — только после ответа сервера
        return block.hello(self._ctx)

    def words(self) -> Mapping[Kind, channel_needs.Handler]:
        return {"keep_ok": self._ok, "keep_none": self._none, "keep_back": self._back}

    def opened(self, server: Server) -> None:
        return None

    def closed(self) -> None:
        self._ctx.ready = False

    def port(self) -> Port | None:
        return None

    def _ok(self, body: Body) -> None:
        self._reply(True, clean_hex(body.get("hash"), 16))

    def _none(self, body: Body) -> None:
        back.traffic_in(self._ctx, body.get("traffic"))
        self._reply(False, "")

    def _reply(self, ok: bool, digest: str) -> None:
        """Серверу предлагать нечего. `keep_ok` — своё, если разошлось (на первый ответ сессии); `keep_none` — своё
        сразу."""
        ctx = self._ctx
        try:
            first, ctx.ready = not ctx.ready, True
            if ok:
                send.acked(ctx, digest)
                if first:
                    send.push(ctx)
                return
            send.push(ctx, force=True)
        except (HostRefused, ApiError) as e:
            log.warning("шлюз: ответ сервера о копии настроек не разобран: %s", e)

    def _back(self, body: Body) -> None:
        ctx = self._ctx
        try:
            act = back.back_in(ctx, body)
            if act != "send":
                ctx.ready = False                         # не собралось или не применилось — своё не шлём
                return
            ctx.ready = True
            send.push(ctx, force=True)
        except (HostRefused, ApiError) as e:
            log.warning("шлюз: блок копии настроек с сервера не разобран: %s", e)


__all__ = ["Part"]
