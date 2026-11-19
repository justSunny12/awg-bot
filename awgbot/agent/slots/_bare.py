"""_bare.py — слот чужой линии («голая карточка»): что читается и какие действия закрыты.

Состояние — ключ `gwlink_line_N` (`store.state.Line`): его пишет и снимает канал по первому слову шлюза, каждому
перенесённому слоту его кладёт программа переноса (`told = false`). Нет ключа — слот пригоден (`Slot.usable`).

Чтение: `Channel.other` (`OtherLine`) — выпуск шлюза (у чужой формы — записанный при входе; `None` — не известен),
линия (`None` — чужая форма), нужный выпуск, кому обновляться, с какого момента и есть ли у карточки действие
«обновить» (`updatable`: поставщик `ForeignUpdate` привязан и отвечает «можно»).

Закрыто для такого слота кодом `line` (`data.need`): смена ключей линка (`rekey`). Документ, доставки, `role`,
слова верхних, I1, сверка расхождения ему не идут — сессии нет (это решают части по `usable`). Решения человека
(`bot_put`, `bot_off`, `lan_nets`, `lan_mode`, `label`, `prefer`, `smb_tunnel_put`) пишутся и уходят, когда шлюз
придёт с линией сервера; замена устройства и «настроить заново» — как у любого слота.
"""
from __future__ import annotations

import logging

from awgbot.agent.slots._ctx import Ctx
from awgbot.agent.slots._slot import row_of
from awgbot.agent.slots.model import LINE, NO_UPDATE, OtherLine, SlotId, Version
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Moment

log = logging.getLogger("awgbot.agent.slots")


def updatable(ctx: Ctx, slot: int) -> bool:
    """Поставщик обновления чужой линии есть и сейчас «можно»; его отказ на вопросе — «нельзя» (строка журнала)."""
    if not ctx.foreign_update.bound:
        return False
    try:
        return bool(ctx.foreign_update.get().can(SlotId(int(slot))))
    except ApiError as e:
        log.warning("slots: поставщик обновления чужой линии не ответил по слоту %s: %s", slot, e)
        return False


def other(ctx: Ctx, slot: int) -> OtherLine | None:
    """Подробности «голой карточки»; слот пригоден — `None`."""
    rec = ctx.store.state.line(int(slot))
    if rec is None:
        return None
    return OtherLine(version=None if rec.version is None else Version(rec.version[:24]),
                     line=None if rec.line is None else Version(rec.line[:24]), need=Version(rec.need[:24]),
                     gateway=rec.gateway, since=Moment(rec.since), updatable=updatable(ctx, slot))


def refuse_line(ctx: Ctx, slot: int) -> None:
    """Слот чужой линии — `failed{why: line, need}`; пригоден — ничего."""
    rec = ctx.store.state.line(int(slot))
    if rec is not None:
        raise ApiError("failed", {"why": LINE, "need": rec.need})


def update_start(ctx: Ctx, slot: int) -> None:
    """Кнопка «обновить» карточки: слот пригоден, поставщика нет или он отвечает «нельзя» — `failed{no_update}`;
    отказ поставщика при начале — как есть."""
    row_of(ctx, slot)
    if ctx.store.state.line(int(slot)) is None or not updatable(ctx, slot):
        raise ApiError("failed", {"why": NO_UPDATE})
    ctx.foreign_update.get().start(SlotId(int(slot)))


__all__ = ["other", "refuse_line", "update_start", "updatable"]
