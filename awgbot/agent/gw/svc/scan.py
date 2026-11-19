"""scan.py — обзор mDNS своей сети и свой список серверу.

Обзор — при заданных своих подсетях (`LAN_SUBNETS` юнита обвязки): имена нужны и соседним шлюзам (связь подсетей),
и устройствам администратора в туннеле («SMB в туннеле» на сервере). Гистерезис: появление — сразу, исчезновение —
после `GONE_AFTER` обзоров подряд (уснувший NAS не роняет кэш DNS соседей перезапусками резолвера); обзор, не
удавшийся вовсе, промахом не считается. Свой список уходит серверу при подключении целиком, дальше — когда обзор
нашёл изменение.
"""
from __future__ import annotations

import logging

from awgbot.agent.gw.svc.ctx import Ctx, rows, service_rec
from awgbot.agent.gw.svc.model import GONE_AFTER
from awgbot.agent.gw.svc.store import LOCAL
from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.wire.gwchan.kinds import Json
from awgbot.agent.wire.gwchan.services import MAX_OWN, clean, clean_host, clean_name, pack
from awgbot.proto.errors import ApiError

log = logging.getLogger("awgbot.agent.gw.svc")


def scan(ctx: Ctx) -> bool:
    """Ответ — изменился ли свой список."""
    with ctx.lock:
        prev = rows(ctx.store.arr(LOCAL))
        try:
            nets = [str(n) for n in ctx.gwhost.env().lan_subnets]
        except (HostRefused, ApiError) as e:
            log.warning("шлюз: строки юнита обвязки не прочитаны — обзора нет: %s", e)
            return False
        if not nets:
            ctx.misses.clear()
            if prev:
                with ctx.store.tx():
                    ctx.store.put(LOCAL, [])
                return True
            return False
        try:
            found_raw = ctx.host.browse()
        except HostRefused as e:
            log.info("шлюз: обзор mDNS не удался: %s", e)
            return False
        cand: list[Json] = [{"t": "_smb._tcp", "n": clean_name(f.name), "h": clean_host(f.host), "p": int(f.port),
                             "a": str(f.addr)} for f in found_raw]
        found = {(s.a, s.p): s for s in clean(cand, nets, MAX_OWN)}
        cur: list[dict[str, object]] = []
        for r in prev:
            a, p = r.get("a"), r.get("p")
            key = (a if isinstance(a, str) else "", p if isinstance(p, int) else 0)
            if key in found:
                ctx.misses.pop(key, None)
                cur.append(service_rec(found.pop(key)))
            else:
                ctx.misses[key] = ctx.misses.get(key, 0) + 1
                if ctx.misses[key] < GONE_AFTER:
                    cur.append(r)
                else:
                    ctx.misses.pop(key, None)
        cur += [service_rec(s) for s in found.values()]
        now = [service_rec(s) for s in clean(_json(cur), nets, MAX_OWN)]
        if now == [service_rec(s) for s in clean(_json(prev), nets, MAX_OWN)]:
            return False
        with ctx.store.tx():
            ctx.store.put(LOCAL, list(now))
    log.info("шлюз: SMB-серверы этой сети: %s", len(now))
    return True


def _json(items: list[dict[str, object]]) -> list[Json]:
    out: list[Json] = []
    for r in items:
        out.append({k: v for k, v in r.items() if isinstance(v, (str, int))})
    return out


def push(ctx: Ctx) -> bool:
    """Свой список серверу; сессии нет — ничего (уйдёт целиком при подключении)."""
    items = clean(_json(rows(ctx.store.arr(LOCAL))), ["0.0.0.0/0"], MAX_OWN)
    try:
        return bool(ctx.channel.send("svc", {"items": pack(items)}))
    except ApiError as e:
        log.warning("шлюз: свой список SMB серверу не ушёл: %s", e)
        return False


__all__ = ["push", "scan"]
