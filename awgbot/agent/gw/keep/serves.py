"""serves.py — исполнение портов, которые модуль gw.keep ставит нижним.

Строятся только над `Api`, который отдала `gw/keep/build.py` (над чужим объектом — `AssemblyError`).

- `Part` — порт `gw.channel.Part`: поля привета `keep_hash`, `keep_new`, `keep_fresh` (в сопряжении — нет);
  входящие `keep_ok` (сервер подтвердил отпечаток; первый ответ сессии — своё, если разошлось), `keep_none` (у
  сервера блока нет — своё сразу), `keep_back` (блок с сервера: молча, вопросом или своё); исходящее `keep`.
- `Asker` — порт `gw.ask.Asker`: вопрос о блоке с сервера (`keep_dev`, `keep_same`).
- `Past` — порт `gw.join.Past`: новая команда подключения снимает вопрос о блоке прежнего сервера (как снятый
  сервером): ответ на него ушёл бы новому серверу, а пока вопрос висит, своё не уходит.
"""
from __future__ import annotations

import logging
from typing import Final, Mapping

from awgbot.agent.gw.ask.model import Answered, Question, Section
from awgbot.agent.gw.channel import needs as channel_needs
from awgbot.agent.gw.channel.model import Server
from awgbot.agent.gw.keep import answer, back, block, send
from awgbot.agent.gw.keep.api import Api
from awgbot.agent.gw.keep.ctx import Ctx
from awgbot.agent.gw.keep.ops import Keep
from awgbot.agent.gw.keep.store import MODULE
from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.kernel.wiring import AssemblyError
from awgbot.agent.wire.gwchan.doc import Print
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
        self._ctx.answered = self._ctx.ready = False      # новая сессия: своё — только после ответа сервера
        return block.hello(self._ctx)

    def words(self) -> Mapping[Kind, channel_needs.Handler]:
        return {"keep_ok": self._ok, "keep_none": self._none, "keep_back": self._back}

    def opened(self, server: Server) -> None:
        return None

    def closed(self) -> None:
        self._ctx.answered = self._ctx.ready = False

    def port(self) -> Port | None:
        return None

    def _ok(self, body: Body) -> None:
        self._reply(True, clean_hex(body.get("hash"), 16))

    def _none(self, body: Body) -> None:
        self._reply(False, "")

    def _reply(self, ok: bool, digest: str) -> None:
        """Серверу предлагать нечего: висящий вопрос снят (иначе «вернуть» применило бы снятое предложение, а своё
        не уходило бы до ответа). `keep_ok` — своё, если разошлось (на первый ответ сессии или после снятого
        вопроса); `keep_none` — своё сразу."""
        ctx = self._ctx
        try:
            dropped = back.ask_drop(ctx, "server")
            first, ctx.ready, ctx.answered = not ctx.ready, True, True
            if ok:
                send.acked(ctx, digest)
                if first or dropped:
                    send.push(ctx)
                return
            send.push(ctx, force=True)
        except (HostRefused, ApiError) as e:
            log.warning("шлюз: ответ сервера о копии настроек не разобран: %s", e)

    def _back(self, body: Body) -> None:
        ctx = self._ctx
        ctx.answered = True
        try:
            act = back.back_in(ctx, body)
            if act != "send":
                ctx.ready = False                         # вопрос висит или не применилось — своё не шлём
                return
            ctx.ready = True
            send.push(ctx, force=True)
        except (HostRefused, ApiError) as e:
            log.warning("шлюз: блок копии настроек с сервера не разобран: %s", e)


class Asker:
    def __init__(self, keep: Api) -> None:
        self._ctx: Final = _ctx(keep)

    def sections(self) -> tuple[Section, ...]:
        return answer.SECTIONS

    def pending(self) -> list[Question]:
        return answer.pending(self._ctx)

    def answer(self, section: Section, server_print: Print, accept: bool) -> Answered:
        return answer.answer(self._ctx, section, server_print, accept)


class Past:
    def __init__(self, keep: Api) -> None:
        self._ctx: Final = _ctx(keep)

    def forget(self) -> None:
        """Снятие и событие «снят» — одной записью в транзакции новой команды; вопроса нет — ничего не пишется."""
        back.ask_drop(self._ctx, "server")


__all__ = ["Asker", "Part", "Past"]
