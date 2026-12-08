"""_slots.py — шлюзы глазами копии: кто держит копию (подключение шлюза командой, смена ключей линка),
что сказать в подписи копии (шлюзы, кто не на связи, событие копии) и строки раздела
копий по слотам.

Копия ждёт факта — фиксации или возврата: при подключении линк стоит на ключах токена, при смене ключей
на диске промежуточные ключи и шлюз может быть уже на новых. Подпись копии — фактами: текст и ссылки на экраны строит тот, кто показывает.
"""
from __future__ import annotations

from typing import Any, Final, Mapping, Sequence

from awgbot.agent.backups._ctx import Ctx
from awgbot.agent.backups.model import Busy, Caption, EventKind, EventWhy, GatewayRef, Offline, SlotRow
from awgbot.agent.slots.model import Channel, Slot
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Moment

_EVENT_KINDS = frozenset(("rekey", "assign", "replace", "remove", "token", "chport", "host", "keep"))


UNKNOWN: Final = "unknown"                 # состояние смены ключей какого-то слота не прочитано


def held(ctx: Ctx) -> Busy | str | None:
    """Что держит копию: занятость (`Busy`), `UNKNOWN` — занятость не узнать (состояние смены ключей слота не
    прочитано), ничто — `None`. «Не узнать» — не «свободно» (копия с промежуточными ключами хуже копии на
    пять минут позже) и не «идёт смена ключей» (её, может, и нет): копия ждёт, а сказать о ней нечего."""
    joins = ctx.slots.joins()
    if joins:
        return Busy(kind="join", slot=joins[0].slot)
    unknown = False
    for s in ctx.slots.list():
        try:
            if ctx.slots.rekey_state(s.id).busy:
                return Busy(kind="rekey", slot=s.id)
        except ApiError:
            unknown = True                         # занятость другого слота — факт, она важнее
    return UNKNOWN if unknown else None


def busy(ctx: Ctx) -> Busy | None:
    """Из-за чего копия сейчас ждёт — для раздела: только известная занятость; не узнать — `None`."""
    got = held(ctx)
    return got if isinstance(got, Busy) else None


def _channel(ctx: Ctx, slot: int) -> Channel | None:
    try:
        return ctx.slots.channel(slot)
    except ApiError:
        return None


def rows(ctx: Ctx, slots: Sequence[Slot]) -> list[SlotRow]:
    """Строки раздела — только где есть что сказать: шлюз другой линии (свои настройки в копию не
    присылает), настройки ещё не приходили, шлюз не на связи (в копии — настройки на `keep_at`)."""
    out = []
    for s in slots:
        ch = _channel(ctx, s.id)
        block = ctx.slots.keep_block(s.id)
        keep_at = block.at if block is not None else None
        if ch is not None and ch.other is not None:
            out.append(SlotRow(slot=s.id, state="outdated", keep_at=keep_at))
        elif keep_at is None:
            out.append(SlotRow(slot=s.id, state="waiting", keep_at=None))
        elif ch is not None and ch.seen_at is not None and not ch.online:
            out.append(SlotRow(slot=s.id, state="offline", keep_at=keep_at))
    return out


def _ref(s: Slot) -> GatewayRef:
    return GatewayRef(slot=s.id, name=str(s.name), label=str(s.label))


def caption(ctx: Ctx, why: Sequence[Mapping[str, Any]] = ()) -> Caption:
    """Подпись копии: все шлюзы, кто из них не на связи (когда был, от какого момента его настройки в
    копии), события копии по отметке; снятый с тех пор слот — без ссылки на карточку (`live` ложно)."""
    slots = ctx.slots.list()
    by_id = {int(s.id): s for s in slots}
    gateways, offline = [], []
    for s in slots:
        ref = _ref(s)
        gateways.append(ref)
        ch = _channel(ctx, s.id)
        block = ctx.slots.keep_block(s.id)
        if ch is not None and ch.seen_at is not None and not ch.online and block is not None:
            offline.append(Offline(gateway=ref, seen=Moment(ch.seen_at), keep_at=Moment(block.at)))
    events = []
    for w in why:
        kind = str(w.get("kind") or "")
        if kind not in _EVENT_KINDS:
            continue
        slot = int(w.get("slot") or 0)
        gw = None
        if 1 <= slot <= 64:
            live = by_id.get(slot)
            gw = _ref(live) if live is not None else GatewayRef(slot=slot, name=str(w.get("name") or "")[:64],
                                                                label=str(w.get("label") or "")[:32], live=False)
        events.append(EventWhy(kind=_kind(kind), gateway=gw))
    return Caption(gateways=gateways, offline=offline, why=events)


def _kind(kind: str) -> EventKind:
    from typing import cast
    return cast(EventKind, kind)


__all__ = ["UNKNOWN", "busy", "caption", "held", "rows"]
