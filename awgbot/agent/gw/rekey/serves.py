"""serves.py — исполнение портов, которые модуль gw.rekey ставит нижним.

Строится только над `Api`, который отдала `gw/rekey/build.py` (над чужим объектом — `AssemblyError`).

- `Part` — порт `gw.channel.Part`: входящие `link_next`, `link_go`, `link_cancel` (очередью обработки сессии, по
  порядку прихода); исходящие `link_ack`, `link_done`; фиксация — в `opened` (первое подписанное слово сервера в
  новой обычной сессии). Полей `hello` и своего порта канала у части нет.
- `Asker` — порт `gw.ask.Asker`: вопрос раздела `link` (отпечаток серверного значения — отпечаток новых ключей,
  «несёт ли линк трафик» — со слов сервера в `role` и по последнему такту линка) и ответ на него.
"""
from __future__ import annotations

from typing import Final, Mapping

from awgbot.agent.gw.ask.model import STALE, Answered, LinkQ, Question, Section
from awgbot.agent.gw.channel import api as channel_api
from awgbot.agent.gw.channel.model import Server
from awgbot.agent.gw.rekey import flow, search
from awgbot.agent.gw.rekey.api import Api
from awgbot.agent.gw.rekey.ctx import Ctx, log
from awgbot.agent.gw.rekey.ops import GwRekey
from awgbot.agent.gw.rekey.store import MODULE
from awgbot.agent.kernel.wiring import AssemblyError
from awgbot.agent.wire.gwchan.doc import Print
from awgbot.agent.wire.gwchan.kinds import Body, HelloPart, Json, Kind
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Port


def _ctx(api: Api) -> Ctx:
    if not isinstance(api, GwRekey):
        raise AssemblyError("исполнение порта gw.rekey — только над модулем gw.rekey этой сборки")
    return api._ctx                                      # общее исполнителя и исполнения порта — внутри пакета


class Part:
    def __init__(self, rekey: Api) -> None:
        self._ctx: Final = _ctx(rekey)

    def name(self) -> str:
        return MODULE

    def hello(self) -> Mapping[HelloPart, Json]:
        return {}

    def words(self) -> Mapping[Kind, channel_api.Handler]:
        return {"link_next": self._next, "link_go": self._go, "link_cancel": self._cancel}

    def urgent(self) -> frozenset[Kind]:
        return frozenset()

    def opened(self, server: Server) -> None:
        search.answered(self._ctx)

    def closed(self) -> None:
        return None

    def port(self) -> Port | None:
        return None

    def _next(self, body: Body) -> None:
        flow.next_in(self._ctx, body)

    def _go(self, body: Body) -> None:
        flow.go(self._ctx, body)

    def _cancel(self, body: Body) -> None:
        flow.cancel(self._ctx, body)


class Asker:
    def __init__(self, rekey: Api) -> None:
        self._ctx: Final = _ctx(rekey)

    def sections(self) -> tuple[Section, ...]:
        return ("link",)

    def pending(self) -> list[Question]:
        st = self._ctx.store.rec()
        if st.get("phase") != "asked":
            return []
        fp = str(st.get("fp") or "")[:16]
        return [Question(section="link", server_print=fp, what=LinkQ(key_print=fp, carries=self._carries()))]

    def answer(self, section: Section, server_print: Print, accept: bool) -> Answered:
        if section != "link":
            raise ApiError("failed", {"why": STALE})
        return flow.answer(self._ctx, server_print, accept)

    def _carries(self) -> bool:
        """Линк сейчас несёт трафик пользователей: переключение его прервёт. Не узнать — не несёт."""
        try:
            return bool(self._ctx.channel.server().carries)
        except Exception as e:                            # noqa: BLE001
            log.info("смена ключей линка: роль слота не прочитана: %s", e)
            return False


__all__ = ["Asker", "Part"]
