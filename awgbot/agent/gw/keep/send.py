"""send.py — отправка своего блока серверу и подтверждение.

Агент — источник правды: блок уезжает словом `keep`, когда настройки разошлись с подтверждёнными сервером (такт
ловит и правки мимо чата), и раз в `TRAFFIC_EVERY_S` с разбросом 0,6…1,4, когда вырос месячный счёт линка. Своё не
шлётся, пока сервер в этой сессии не ответил на привет (`keep_back` / `keep_none` / `keep_ok`), и пока висит вопрос
о блоке с сервера (ответ человека решит).
"""
from __future__ import annotations

import logging

from awgbot.agent.gw.keep import block
from awgbot.agent.gw.keep.ctx import Ctx
from awgbot.agent.gw.keep.model import TRAFFIC_EVERY_S
from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.wire.gwchan import keep
from awgbot.agent.wire.gwchan.keep import Traffic
from awgbot.proto.errors import ApiError

log = logging.getLogger("awgbot.agent.gw.keep")


def _int(v: object) -> int:
    return v if isinstance(v, int) and not isinstance(v, bool) else 0


def due(ctx: Ctx, digest: str, traffic: Traffic | None) -> bool:
    """Пора ли: настройки разошлись с подтверждёнными, или счёт линка вырос и прошёл срок (счёт нового месяца — как
    впервые)."""
    if digest != ctx.store.acked():
        return True
    if traffic is None:
        return False
    last = ctx.store.sent()
    at = last.get("at")
    if not isinstance(at, str) or not at:
        return True
    if last.get("month") and last.get("month") != traffic.month:
        return True
    if traffic.rx + traffic.tx <= _int(last.get("sum")):
        return False
    try:
        age = ctx.clock.now().timestamp() - ctx.clock.parse(at).timestamp()
    except ValueError:
        return True
    return age >= (_int(last.get("due")) or TRAFFIC_EVERY_S)


def push(ctx: Ctx, *, force: bool = False) -> bool:
    """Отправить свой блок, если пора (`force` — ответ на `keep_none`, итог применения или ответа человека). Ответ —
    ушёл ли."""
    with ctx.lock:
        if not ctx.ready or ctx.store.ask():
            return False
        try:
            if not ctx.channel.state().online:
                return False
            items = block.collect(ctx)
        except (HostRefused, ApiError) as e:
            log.info("шлюз: блок копии настроек не собран: %s", e)
            return False
        digest = keep.print_(items)
        traffic = block.traffic_now(ctx)
        if not force and not due(ctx, digest, traffic):
            return False
        body = keep.block(items, at=str(ctx.clock.moment()), traffic=traffic)
        try:
            gone = ctx.channel.send("keep", body)
        except ApiError as e:
            log.warning("шлюз: блок копии настроек не ушёл: %s", e)
            return False
        if not gone:
            return False
        rec: dict[str, object] = {"at": str(ctx.clock.moment()), "due": int(TRAFFIC_EVERY_S * ctx.jitter(0.6, 1.4)),
                                  "sum": (traffic.rx + traffic.tx) if traffic else 0,
                                  "month": traffic.month if traffic else "", "hash": digest}
        with ctx.store.tx():
            ctx.store.synced_put()
            ctx.store.sent_put(rec)
        return True


def acked(ctx: Ctx, digest: str) -> None:
    """`keep_ok`: сервер подтвердил отпечаток — установка синхронизирована."""
    with ctx.store.tx():
        ctx.store.acked_put(digest)
        ctx.store.synced_put()


__all__ = ["acked", "due", "push"]
