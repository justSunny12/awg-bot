"""status.py — SMB в туннеле в мониторе: состояние и проверки группы `svc` (видны в мониторе, уведомлений не шлют —
соседи, которых нет, не авария).

Сначала демон: без него обвязка программу обзора не ставит, и совет про восстановление на шлюзе без NAS был бы
пустым — avahi не запущен: функция выключена, строки в «🩺 Здоровье» нет (`off`). Демон есть, а программы обзора нет —
сама не появится: проверка красная (в счёт проблем; группа мягкая — уведомлений нет). Записи соседей применены —
свой резолвер спрашивается живьём, отдаёт ли он их (PTR обзора `_smb._tcp.<домен обзора>`, запрос наружу не уходит):
отдаёт — зелёная с их числом, не отдаёт — красная, не ответил — «не проверено» («не узнать ≠ нет»).
"""
from __future__ import annotations

from typing import Final, get_args

from awgbot.agent.gw.channel.model import Broken
from awgbot.agent.gw.host.model import Env
from awgbot.agent.gw.mon.model import Check, CheckCode, Note
from awgbot.agent.gw.svc.ctx import Ctx, rows
from awgbot.agent.gw.svc.model import Smb
from awgbot.agent.gw.svc.store import ERROR, LOCAL, PEER, SEEN
from awgbot.agent.kernel.host import HostRefused
from awgbot.core.dns.model import BROWSE_DOMAIN, SERVICE_TYPES
from awgbot.proto.types import sys_text

_BROKEN: Final[dict[str, Broken]] = {b: b for b in get_args(Broken)}
AVAHI: Final = "avahi-daemon"
BROWSE: Final = "avahi-browse"


def _check(code: CheckCode, ok: bool | None, note: Note | None = None, *, off: bool = False) -> Check:
    return Check(code, ok, "svc", off=off, note=note)


def smb_rec(s: Smb) -> dict[str, object]:
    return {"active": s.active, "own": list(s.own), "peer": list(s.peer), "ever": s.ever, "broken": s.broken,
            "detail": s.detail}


def smb_of(raw: dict[str, object]) -> Smb | None:
    """SMB в туннеле по последнему такту; такта ещё не было — `None`."""
    if not raw:
        return None
    own, peer = raw.get("own"), raw.get("peer")
    return Smb(active=raw.get("active") is True,
               own=tuple(str(x)[:63] for x in own) if isinstance(own, list) else (),
               peer=tuple(str(x)[:63] for x in peer) if isinstance(peer, list) else (),
               ever=raw.get("ever") is True, broken=_BROKEN.get(str(raw.get("broken") or ""), ""),
               detail=sys_text(str(raw.get("detail") or "")))


def smb_now(ctx: Ctx, env: Env) -> Smb:
    """SMB в туннеле по своим записям и строкам юнита (без обращений к хосту)."""
    peer = ctx.store.obj(PEER)
    items = rows(peer.get("items"))
    err = ctx.store.obj(ERROR)
    own = rows(ctx.store.arr(LOCAL))
    return Smb(active=bool(env.lan_subnets), own=tuple(str(r.get("n") or "")[:63] for r in own),
               peer=tuple(str(r.get("n") or "")[:63] for r in items),
               ever=bool(peer) or not env.peer_lan_nets,   # подсетей соседей нет — ждать от сервера нечего
               broken=_BROKEN.get(str(err.get("broken") or ""), ""), detail=sys_text(str(err.get("detail") or "")))


def remember(ctx: Ctx, smb: Smb) -> None:
    with ctx.store.tx():
        ctx.store.put(SEEN, smb_rec(smb))


def _peers_served(ctx: Ctx) -> bool | None:
    """Отдаёт ли свой резолвер записи соседей; не ответил — `None`."""
    try:
        return bool(ctx.host.query(f"{SERVICE_TYPES[0]}.{BROWSE_DOMAIN}", "PTR"))
    except HostRefused:
        return None


def status(ctx: Ctx, env: Env | None) -> tuple[Smb | None, tuple[Check, ...]]:
    """Состояние и проверки по строкам юнита `env` (обход такта); не прочитаны — прежнее состояние и «не узнать», а
    не «выключено»."""
    if env is None:
        return smb_of(ctx.store.obj(SEEN)), (_check("smb_own", None, Note("unread")),)
    smb = smb_now(ctx, env)
    if not smb.active:
        return smb, ()
    items = rows(ctx.store.obj(PEER).get("items"))
    err = ctx.store.obj(ERROR)
    checks: list[Check] = []
    try:
        avahi = ctx.host.avahi().active
        demon: bool | None = None if avahi == "" else avahi == "active"
    except HostRefused:
        demon = None
    try:
        ready: bool | None = ctx.host.browse_ready()
    except HostRefused:
        ready = None
    if demon is False:
        checks.append(_check("smb_own", None, Note("off", names=(AVAHI,)), off=True))
    elif ready is False:
        checks.append(_check("smb_own", False, Note("missing", names=(BROWSE,))))
    elif ready is None:
        checks.append(_check("smb_own", None, Note("unread")))
    else:
        checks.append(_check("smb_own", True, Note("count", number=len(smb.own))))
    if err:
        checks.append(_check("smb_peers", False, Note("failed", names=(smb.broken,) if smb.broken else ())))
    elif items:
        served = _peers_served(ctx)
        note = (Note("count", number=len(items)) if served else
                Note("missing", number=len(items)) if served is False else Note("unread"))
        checks.append(_check("smb_peers", served, note))
    return smb, tuple(checks)


__all__ = ["remember", "smb_now", "smb_of", "smb_rec", "status"]
