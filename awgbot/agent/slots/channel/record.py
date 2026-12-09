"""record.py — что канал пишет о сессии в базу: открыта (с какого момента, выпуск и линия шлюза), последний раз на
связи, последний отказ сессии.

Ключи слота (`store.state`): `gwlink_session_N = {since, agent, line}` — сессия открыта; `gwlink_seen_N` — когда
шлюз последний раз был на связи; `gwlink_error_N = {code, at}` — последний отказ сессии (`model.ChannelFault`);
`gwlink_snap_rev_N` — нумерация дельт снимка живёт в сессии: закрытие её снимает, следующая сессия начнётся с
полного снимка.

Закрытие пишет «был на связи» только если запись о сессии ещё есть: её снимают снятие слота и замена устройства —
тогда это была сессия прежнего устройства, и её конец о нынешнем ничего не говорит. На старте слушателя записей
сессий быть не может (сокеты умерли вместе с прежним ходом): они снимаются, «последний раз» — нет.
"""
from __future__ import annotations

from typing import Callable, Final, Iterable, get_args

from awgbot.agent.slots._ctx import Ctx
from awgbot.agent.slots.model import ChannelFault, Fault
from awgbot.agent.wire.gwchan.kinds import Json
from awgbot.proto.types import VERSION_MAX, Moment

_FAULTS: Final[dict[str, ChannelFault]] = {c: c for c in get_args(ChannelFault)}


def opened(ctx: Ctx, slot: int, agent: str, line: str, back: Callable[[], None] | None = None) -> bool:
    """Сессия открыта: запись, «на связи», отказ снят. Строки слота нет (сняли, пока шлюз здоровался) — ничего и
    `False`. `back` — шаг той же транзакции (снятие «чужой линии»)."""
    now = ctx.clock.moment()
    with ctx.store.tx(immediate=True):
        if ctx.store.rows.get(int(slot)) is None:
            return False
        if back is not None:
            back()
        ctx.store.state.put_json("gwlink_session", {"since": now, "agent": agent[:VERSION_MAX], "line": line[:VERSION_MAX]}, int(slot))
        ctx.store.state.put("gwlink_seen", now, int(slot))
        ctx.store.state.drop("gwlink_error", int(slot))
    return True


def closed(ctx: Ctx, slot: int) -> None:
    with ctx.store.tx(immediate=True):
        if ctx.store.state.text("gwlink_session", int(slot)) is not None:
            ctx.store.state.drop("gwlink_session", int(slot))
            ctx.store.state.put("gwlink_seen", ctx.clock.moment(), int(slot))
        ctx.store.state.drop("gwlink_snap_rev", int(slot))


def reset(ctx: Ctx) -> None:
    """Старт слушателя: живых сессий нет."""
    rows = ctx.store.rows.all()
    with ctx.store.tx(immediate=True):
        for row in rows:
            ctx.store.state.drop("gwlink_session", row.id)
            ctx.store.state.drop("gwlink_snap_rev", row.id)


def seen(ctx: Ctx, slots: Iterable[int]) -> None:
    """«Последний раз на связи» — правда и для живой сессии со свежим рукопожатием линка."""
    ids = [int(s) for s in slots]
    if not ids:
        return
    now = ctx.clock.moment()
    with ctx.store.tx(immediate=True):
        for slot in ids:
            if ctx.store.rows.get(slot) is not None:
                ctx.store.state.put("gwlink_seen", now, slot)


def seen_at(ctx: Ctx, slot: int) -> Moment | None:
    """«Последний раз на связи» как он записан; не было — `None`."""
    got = ctx.store.state.text("gwlink_seen", int(slot))
    return Moment(got) if got else None


def fault(ctx: Ctx, slot: int, code: ChannelFault) -> None:
    """Почему сервер оборвал сессию слота (без этого «нет связи» осталось бы без причины)."""
    with ctx.store.tx(immediate=True):
        if ctx.store.rows.get(int(slot)) is not None:
            ctx.store.state.put_json("gwlink_error", {"code": code, "at": ctx.clock.moment()}, int(slot))


def session(ctx: Ctx, slot: int) -> dict[str, Json] | None:
    got = ctx.store.state.obj("gwlink_session", int(slot))
    return got or None


def fault_of(ctx: Ctx, slot: int) -> Fault | None:
    got = ctx.store.state.obj("gwlink_error", int(slot))
    raw, at = got.get("code"), got.get("at")
    code = _FAULTS.get(raw) if isinstance(raw, str) else None
    if code is None or not isinstance(at, str) or not at:
        return None
    return Fault(code=code, at=Moment(at))


__all__ = ["closed", "fault", "fault_of", "opened", "reset", "seen", "seen_at", "session"]
