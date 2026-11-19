"""chport.py — порт канала конфигурации: смена без обрыва.

Порт — настройка `app.routing.link_channel_port`; шлюзу он едет в разделе `env` документа. Сменили порт — прежний
остаётся в слушателях и файерволе, пока шлюзы не переедут на новый, но не дольше недели: ключ `gw_chport_prev`
= «порт|момент смены», `gw_chport_cur` — последний замеченный порт. Смену замечает реакция на правку настройки, а
правку, сделанную, пока процесс стоял, — шаг старта и такт доставки. Чтение ничего не пишет: отслуживший прежний
порт снимает следующая сверка.
"""
from __future__ import annotations

import logging
from datetime import timedelta
from typing import Final

from awgbot.agent.slots import _slot
from awgbot.agent.slots._ctx import Ctx
from awgbot.agent.slots.model import CHANNEL_PORT, ChannelPorts
from awgbot.proto.types import Port

log = logging.getLogger("awgbot.agent.slots")

PREV_DAYS: Final = 7


def _cur(ctx: Ctx) -> int:
    return int(ctx.conf.get(CHANNEL_PORT))


def _prev(ctx: Ctx, cur: int) -> tuple[int, bool] | None:
    """(прежний порт, отслужил ли); записи нет или она о нынешнем порте — `None`."""
    port, _, since = (ctx.store.state.text("gw_chport_prev") or "").partition("|")
    if not port.isdigit() or int(port) == cur or not since:
        return None
    try:
        expired = ctx.clock.now() - ctx.clock.parse(since) >= timedelta(days=PREV_DAYS)
    except ValueError:
        expired = True
    return int(port), expired


def port(ctx: Ctx) -> Port:
    """Настроенный порт канала — и без своих развёрнутых слотов (резерву: гостевой канал для шлюзов основы)."""
    return Port(_cur(ctx))


def ports(ctx: Ctx) -> ChannelPorts:
    """Нынешний порт (слоты не развёрнуты — `None`) и прежний, пока не отслужил неделю."""
    if _slot.base_link(ctx) is None:
        return ChannelPorts(port=None, extra=[])
    cur = _cur(ctx)
    prev = _prev(ctx, cur)
    extra = [Port(prev[0])] if prev is not None and not prev[1] else []
    return ChannelPorts(port=Port(cur), extra=extra)


def tick(ctx: Ctx) -> bool:
    """Заметить смену порта и снять отслуживший прежний. Ответ — порт сменился."""
    cur = _cur(ctx)
    known = ctx.store.state.text("gw_chport_cur") or ""
    prev = _prev(ctx, cur)
    if known == str(cur) and (prev is None or not prev[1]):
        return False
    changed = known.isdigit() and int(known) != cur
    with ctx.store.tx(immediate=True):
        if changed:
            ctx.store.state.put("gw_chport_prev", f"{known}|{ctx.clock.moment()}")
        elif prev is not None and prev[1]:
            ctx.store.state.drop("gw_chport_prev")
        ctx.store.state.put("gw_chport_cur", str(cur))
    if changed:
        log.info("slots: порт канала сменился %s → %s, прежний слушаю ещё %s дн", known, cur, PREV_DAYS)
    return changed


__all__ = ["PREV_DAYS", "port", "ports", "tick"]
