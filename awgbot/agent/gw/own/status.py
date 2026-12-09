"""status.py — свои списки в мониторе: состояние синхронизации и проверка группы `own` (видна в мониторе,
уведомлений не шлёт).

Порядок решений: помощник старого образца → поломка применения → правки ждут без связи → правки без ответа
сервера дольше `STALE_SERVER_S` → правки ждут ответа → сервер не принял домены → сверено (или первый канон ещё не
пришёл). Проверка — в том же порядке, но отметка «набор адресов не перестроен» (`unfilled`) идёт в ней сразу за
поломкой применения: положение синхронизации она не меняет. Счётчики, которые служба хоста не отдала, — `None`:
«не прочитано», а не «списки пусты».
"""
from __future__ import annotations

import logging
from dataclasses import replace
from datetime import timedelta
from typing import Final, get_args

from awgbot.agent.gw.channel.model import Broken
from awgbot.agent.gw.model import Check, Note
from awgbot.agent.gw.own import edits
from awgbot.agent.gw.own.ctx import Ctx
from awgbot.agent.gw.own.model import Own, Rejected, Sync
from awgbot.agent.gw.own.store import BASE, ERROR, REJECTED, SEEN, UNFILLED
from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.wire.gwchan.ownlists import RejectWhy
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Moment, sys_text

log = logging.getLogger("awgbot.agent.gw.own")

STALE_SERVER_S: Final = 600                      # правки без ответа сервера дольше — «обнови бот сервера»
_BROKEN: Final[dict[str, Broken]] = {b: b for b in get_args(Broken)}
_REJ: Final[dict[str, RejectWhy]] = {w: w for w in get_args(RejectWhy)}
_SYNC: Final[dict[str, Sync]] = {w: w for w in get_args(Sync)}
OFF: Final = Own(vpn=0, ru=0, active=False, sync="off", pending=0, broken="", detail="", rejected=())


def _rejected(raw: list[object]) -> tuple[Rejected, ...]:
    out: list[Rejected] = []
    for r in raw:
        if isinstance(r, list) and len(r) >= 2:
            out.append(Rejected(domain=str(r[0])[:253], why=_REJ.get(str(r[1]), "unknown")))
    return tuple(out)


def own_rec(o: Own) -> dict[str, object]:
    return {"vpn": o.vpn, "ru": o.ru, "active": o.active, "sync": o.sync, "pending": o.pending, "broken": o.broken,
            "detail": o.detail, "rejected": [[r.domain, r.why] for r in o.rejected]}


def unfilled_of(ctx: Ctx) -> bool:
    """Отметка «набор адресов не перестроен» — факт последнего вызова помощника; записи нет — отметки нет."""
    return ctx.store.text(UNFILLED) == "1"


def mark_unfilled(ctx: Ctx, on: bool) -> None:
    """Поставить или снять отметку по итогу вызова помощника — под замком модуля, в транзакции вызывающего."""
    ctx.store.put_text(UNFILLED, "1" if on else "")


def seen(ctx: Ctx) -> Own:
    """Свои списки по последней сверке и отметка вызова помощника — та, что записана сейчас: канон или правка до
    первой сверки (или после последней) видны сразу, без такта."""
    return replace(own_of(ctx.store.obj(SEEN)), unfilled=unfilled_of(ctx))


def own_of(raw: dict[str, object]) -> Own:
    """Свои списки по последней сверке из записи `seen`; записи нет — синхронизация выключена."""
    if not raw:
        return OFF
    sync = _SYNC.get(str(raw.get("sync") or ""), "off")
    rej = raw.get("rejected")
    return Own(vpn=_count(raw.get("vpn")), ru=_count(raw.get("ru")), active=raw.get("active") is True, sync=sync,
               pending=_n(raw.get("pending")), broken=_BROKEN.get(str(raw.get("broken") or ""), ""),
               detail=sys_text(str(raw.get("detail") or "")), rejected=_rejected(rej if isinstance(rej, list) else []))


def _n(v: object) -> int:
    return v if isinstance(v, int) and not isinstance(v, bool) and v >= 0 else 0


def _count(v: object) -> int | None:
    """Счётчик записи `seen`; не записан (служба хоста на той сверке его не отдала) — `None`, а не ноль."""
    return v if isinstance(v, int) and not isinstance(v, bool) and v >= 0 else None


def status(ctx: Ctx, on: bool | None) -> tuple[Own, tuple[Check, ...]]:
    """Состояние и проверка при режиме VPN-транзита `on` (такт — по обходу, правка — живым чтением); не узнать —
    прежнее состояние и «не прочитано», а не «выключено»."""
    if on is None:
        return seen(ctx), (Check("own_lists", None, "own", note=Note("unread")),)
    if not on:
        # отметка — факт вызова помощника, а не режима: выключение VPN-транзита её не снимает
        return replace(OFF, unfilled=unfilled_of(ctx)), ()
    vpn: int | None
    ru: int | None
    try:
        counts = ctx.host.counts()
        vpn, ru, has_sync = int(counts.own_vpn), int(counts.own_ru), bool(counts.own_sync)
    except HostRefused as e:
        log.warning("свои списки: счётчики не прочитаны: %s", e)
        vpn = ru = None                            # не прочитано — не «списки пусты»
        has_sync = True                            # не узнать — не «старого образца»
    p = edits.pending(ctx)
    n = len(edits.events_of(p))
    err = ctx.store.obj(ERROR)
    rej = _rejected(ctx.store.arr(REJECTED))
    synced = bool(ctx.store.obj(BASE))
    try:
        online = bool(ctx.channel.state().online)
    except ApiError:
        online = False
    waited = timedelta(0)
    sent_at = p.get("sent_at")
    if isinstance(sent_at, str) and sent_at:
        try:
            waited = ctx.clock.now() - ctx.clock.parse(sent_at)
        except ValueError:
            waited = timedelta(0)
    broken: Broken = _BROKEN.get(str(err.get("broken") or ""), "")
    detail = sys_text(str(err.get("detail") or ""))
    unfilled = unfilled_of(ctx)
    sync: Sync
    if not has_sync:
        sync, check = "old_script", Check("own_lists", None, "own", note=Note("old_script"))
    elif err:
        sync, check = "failed", Check("own_lists", False, "own",
                                      note=Note("failed", names=(broken,) if broken else ()))
    elif n and not online:
        sync, check = "no_link", Check("own_lists", None, "own", note=Note("no_link", number=n))
    elif n and waited > timedelta(seconds=STALE_SERVER_S):
        # момент отправки, а не минуты ожидания: минуты другие каждый такт и переписывали бы запись замера монитора;
        # сколько ждём, считает показ от момента и своих часов
        sync, check = "stale_server", Check("own_lists", None, "own", note=Note("stale_server", since=Moment(str(sent_at))))
    elif n:
        sync, check = "pending", Check("own_lists", None, "own", note=Note("pending", number=n))
    elif rej:
        sync, check = "rejected", Check("own_lists", None, "own",
                                        note=Note("rejected", number=len(rej), names=(rej[0].domain[:64], rej[0].why)))
    elif synced:
        sync, check = "synced", Check("own_lists", True, "own", note=Note("synced"))
    else:
        sync, check = "first", Check("own_lists", True, "own", note=Note("first"))
    if unfilled and sync not in ("old_script", "failed"):
        # положение синхронизации — своё (канон применён, правки ушли), а проверка — о трафике: списки записаны, набор
        # прежний, домен, перенесённый в туннель, идёт мимо VPN; очередь и ответ сервера этого не исправят
        check = Check("own_lists", False, "own", note=Note("unfilled"))
    own = Own(vpn=vpn, ru=ru, active=True, sync=sync, pending=n, broken=broken, detail=detail, rejected=rej,
              unfilled=unfilled)
    return own, (check,)


__all__ = ["OFF", "STALE_SERVER_S", "mark_unfilled", "own_of", "own_rec", "seen", "status", "unfilled_of"]
