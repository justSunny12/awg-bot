"""ping.py — пинг с сервера до шлюза по линку и его память.

Удачный замер помнится сутки (`routing_gw_ping_N` = «мс момент»), неудачный — пять минут в памяти процесса: при
лежащем шлюзе каждое открытие карточки иначе стоило бы трёх пингов по две секунды. Шлюз не ответил — удачный замер
снимается. Служба хоста не ответила (отказ, занята, молчит) — это не «шлюз не отвечает»: память не трогается,
отказ отпускается общей формой. Память — у каждого слота своя; неудача — в памяти процесса под малым замком
(`Live.ping_fail`), не под замком переходов: её читает каждое чтение линка, а замок переходов держится через шаги
службы хоста.
"""
from __future__ import annotations

from typing import Final

from awgbot.agent.slots import _slot
from awgbot.agent.slots._ctx import Ctx
from awgbot.agent.slots.model import Ping
from awgbot.proto.types import Moment

TTL_S: Final = 24 * 3600
FAIL_TTL_S: Final = 300


def cached(ctx: Ctx, slot: int) -> Ping | None:
    """Удачный замер не старше суток."""
    raw = ctx.store.state.text("routing_gw_ping", int(slot)) or ""
    ms, _, at = raw.partition(" ")
    if not at:
        return None
    try:
        value = int(ms)
        age = ctx.clock.now().timestamp() - ctx.clock.parse(at).timestamp()
    except ValueError:
        return None
    if value < 0 or age > TTL_S:
        return None
    return Ping(ms=value, at=Moment(at))


def failed_recently(ctx: Ctx, slot: int) -> bool:
    at = ctx.live.ping_failed_at(int(slot))
    return at is not None and ctx.monotonic() - at < FAIL_TTL_S


def ping(ctx: Ctx, slot: int) -> int | None:
    row = _slot.row_of(ctx, slot)
    ms = ctx.host.slot_ping(row.link_if)               # отказ службы хоста — как есть, память не тронута
    st = ctx.store.state
    if ms is None:
        ctx.live.ping_fail(row.id, ctx.monotonic())
        if st.text("routing_gw_ping", row.id):
            with ctx.store.tx():
                st.drop("routing_gw_ping", row.id)
        return None
    ctx.live.ping_ok(row.id)
    with ctx.store.tx():
        st.put("routing_gw_ping", f"{int(ms)} {ctx.clock.moment()}", row.id)
    return int(ms)


__all__ = ["FAIL_TTL_S", "TTL_S", "cached", "failed_recently", "ping"]
