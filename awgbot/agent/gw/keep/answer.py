"""answer.py — вопрос о блоке с сервера (разделы `keep`, `keep_dev`, `keep_same` — владелец за портом
`gw.ask.Asker`) и ответ человека.

«Вернуть / перенести» — применить блок; «оставить» — своё остаётся, сервер сохранит его. Не применилось — вопрос
остаётся, ответа серверу нет: своё не уходит.
"""
from __future__ import annotations

from typing import Final, Mapping, NoReturn, cast

from awgbot.agent.gw.ask.model import STALE, Answered, KeepQ, Question, Section
from awgbot.agent.gw.keep import back, block, send
from awgbot.agent.gw.keep.ctx import Ctx
from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.wire.gwchan import keep
from awgbot.agent.wire.gwchan.kinds import Json
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Moment

SECTIONS: Final[tuple[Section, ...]] = ("keep", "keep_dev", "keep_same")


def _moment(ctx: Ctx, raw: object) -> Moment | None:
    if not isinstance(raw, str) or not raw:
        return None
    try:
        return ctx.clock.moment(ctx.clock.parse(raw))
    except ValueError:
        return None


def pending(ctx: Ctx) -> list[Question]:
    asked = ctx.store.ask()
    if not asked:
        return []
    items = keep.clean(_items(asked))
    try:
        groups = block.differs(block.collect(ctx), items)
        source = ctx.cfg.document().server_name
    except (HostRefused, ApiError):
        groups, source = (), ""
    return [Question(section=back.section_of(asked.get("why")), server_print=str(asked.get("hash") or "")[:16],
                     what=KeepQ(other=asked.get("other") is True, source=source[:64],
                                at=_moment(ctx, asked.get("at")), groups=groups,
                                backup_at=_moment(ctx, asked.get("from"))))]


def _items(asked: Mapping[str, object]) -> Json:
    raw = asked.get("items")
    return cast(Json, raw) if isinstance(raw, dict) else None


def _stale() -> NoReturn:
    raise ApiError("failed", {"why": STALE})


def answer(ctx: Ctx, section: Section, server_print: str, accept: bool) -> Answered:
    asked = ctx.store.ask()
    if not asked or back.section_of(asked.get("why")) != section or str(asked.get("hash") or "") != server_print:
        _stale()
    if accept:
        try:
            back.apply(ctx, keep.clean(_items(asked)))
        except back.NotApplied as e:
            raise ApiError("failed", {"why": "keep_not_applied", "detail": e.detail}) from None
    with ctx.store.tx():
        ctx.store.answered_put(server_print)
        ctx.store.synced_put()
        ctx.store.ask_put(None)
        ctx.ask.closed(section, "answered")
    # свой блок — сразу, если сервер в этой сессии уже ответил на привет (вопрос повесил его же `keep_back`); иначе —
    # ответом на следующий привет: на прежний отпечаток сервер спросит, и агент ответит своим без вопроса
    if ctx.answered:
        ctx.ready = True
    send.push(ctx, force=True)
    return Answered(section=section, accepted=accept)


__all__ = ["SECTIONS", "answer", "pending"]
