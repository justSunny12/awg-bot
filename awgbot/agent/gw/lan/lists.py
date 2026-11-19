"""lists.py — своя задача списков VPN-транзита (кнопка и такт `gw.lan.lists`): помощник скачивает фиды через
аплинк и кладёт их в резолвер и набор.

Пока фиды возит канал, такт никуда не ходит: локальный адрес за фидами на GitHub не ходит; канал замолчал — такт
сам вернётся к скачиванию. Кнопка качает всегда: человек просит обновить сейчас, и ждать канала он не просил.
Счёт провалов подряд ведётся здесь: ручной успех его сбрасывает;
`FAILS_TO_TELL` провалов подряд — событие (один раз на серию: следующее — только после успеха и новой серии).
"""
from __future__ import annotations

import logging

from awgbot.agent.gw.lan import feeds
from awgbot.agent.gw.lan.ctx import Ctx
from awgbot.agent.gw.lan.model import FAILS_TO_TELL, Lists, ListsWhy
from awgbot.agent.kernel.host import HostRefused
from awgbot.proto import events as ev
from awgbot.proto.errors import ApiError
from awgbot.proto.types import sys_text

log = logging.getLogger("awgbot.agent.gw.lan")


def lan_on(ctx: Ctx) -> bool | None:
    """Включён ли VPN-транзит по юниту обвязки; не узнать — `None`."""
    try:
        return bool(ctx.gwhost.env().lan_mode)
    except (HostRefused, ApiError) as e:
        log.warning("шлюз: строки юнита обвязки не прочитаны: %s", e)
        return None


def refresh(ctx: Ctx) -> Lists:
    """Обновить списки сейчас (кнопка и такт)."""
    why: ListsWhy = ""
    detail = ""
    with ctx.lists_lock:
        try:
            ran = ctx.host.lists_refresh(False)
            if ran.end != "ok":
                why, detail = "failed", sys_text(ran.text or str(ran.why or ran.end))
        except HostRefused as e:
            r = e.refusal
            why = ("no_helper" if r.code == "unavailable" and r.why == "script"
                   else "busy" if r.code == "busy" else "failed")
            detail = r.detail
    fails = int(_n(ctx.store.fails().get("n"))) + 1 if why else 0
    with ctx.store.tx():
        ctx.store.fails_put({"n": fails, "why": why, "detail": detail} if why else {"n": 0})
        if why and fails == FAILS_TO_TELL:
            fields: dict[str, object] = {"reason": why}
            if detail:
                fields["os"] = detail
            ctx.events.emit(ev.evt_gateway_transit_lists_failed, "", fields)
    if why:
        log.warning("шлюз: списки локальной сети не обновились: %s %s", why, detail)
        return Lists(ok=False, why=why, detail=detail)
    log.info("шлюз: списки локальной сети обновлены")
    return Lists(ok=True)


def tick(ctx: Ctx) -> None:
    """Такт: VPN-транзит выключен (или не узнать) — холостой; фиды возит канал — никуда не ходит."""
    if not lan_on(ctx):
        return
    if feeds.fresh(ctx):
        log.info("шлюз: фиды локальной сети привозит канал — сам не качаю")
        return
    refresh(ctx)


def _n(v: object) -> int:
    return v if isinstance(v, int) and not isinstance(v, bool) and v >= 0 else 0


__all__ = ["lan_on", "refresh", "tick"]
