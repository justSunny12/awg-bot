"""_bare.py — слот чужой линии («голая карточка»): что читается и какие действия закрыты.

Состояние — ключ `gwlink_line_N` (`store.state.Line`): его пишет и снимает канал по первому слову шлюза. Нет
ключа — слот пригоден (`Slot.usable`).

Чтение: `Channel.other` (`OtherLine`) — выпуск и линия шлюза, нужный выпуск, кому обновляться, с какого момента.

Закрыто для такого слота кодом `line` (`data.need`): смена ключей линка (`rekey`). Документ, доставки, `role`,
слова верхних, I1, сверка расхождения ему не идут — сессии нет (это решают части по `usable`). Решения человека
(`bot_put`, `lan_nets`, `lan_mode`, `label`, `prefer`, `smb_tunnel_put`) пишутся и уходят, когда шлюз
придёт с линией сервера; замена устройства и «настроить заново» — как у любого слота.
"""
from __future__ import annotations

from awgbot.agent.slots._ctx import Ctx
from awgbot.agent.slots.model import LINE, OtherLine
from awgbot.proto.errors import ApiError
from awgbot.proto.types import VERSION_MAX, Moment, Version


def other(ctx: Ctx, slot: int) -> OtherLine | None:
    """Подробности «голой карточки»; слот пригоден — `None`."""
    rec = ctx.store.state.line(int(slot))
    if rec is None:
        return None
    return OtherLine(version=None if rec.version is None else Version(rec.version[:VERSION_MAX]),
                     line=None if rec.line is None else Version(rec.line[:VERSION_MAX]), need=Version(rec.need[:VERSION_MAX]),
                     gateway=rec.gateway, since=Moment(rec.since))


def refuse_line(ctx: Ctx, slot: int) -> None:
    """Слот чужой линии — `failed{why: line, need}`; пригоден — ничего."""
    rec = ctx.store.state.line(int(slot))
    if rec is not None:
        raise ApiError("failed", {"why": LINE, "need": rec.need})


__all__ = ["other", "refuse_line"]
