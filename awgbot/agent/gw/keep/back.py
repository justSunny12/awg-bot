"""back.py — блок с сервера (`keep_back`): применение, файервол из копии.

Сторона шлюза конечная, вопросов нет: выбор «переносить ли настройки» сделан на сервере при запуске замены — он
либо шлёт блок, либо отвечает `keep_none`; счёт месяца линка едет в обоих (`traffic_in`). Блок прежнего устройства (`device`) и блок этой машины на чистой
установке применяются молча (итог событием); блок этой машины на поправленной здесь установке не применяется —
своё остаётся и уходит серверу. Сбой применения ничего не теряет: своё серверу не уходит (единственная копия блока
— на сервере), записанное возвращается к прежнему; повтор — новой сессией.

Блок — SSH-доступ: все значения проверяются до первой записи, записываются одним вызовом. Перевыставление обвязки
после записи — сразу, занято — тактом.
"""
from __future__ import annotations

import logging
from typing import Literal, cast

from awgbot.agent.gw.keep import block
from awgbot.agent.gw.keep.ctx import Ctx
from awgbot.agent.gw.keep.model import NotReturned, Why
from awgbot.agent.gw.sshaccess.model import Saved
from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.wire.gwchan import keep
from awgbot.agent.wire.gwchan.keep import Items, KeepGroup
from awgbot.agent.wire.gwchan.kinds import KEEP_WHY, Body, Json
from awgbot.proto import events as ev
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Bytes, OS_TEXT_MAX, sys_text

log = logging.getLogger("awgbot.agent.gw.keep")

Action = Literal["send", "wait"]


class NotApplied(Exception):
    """Блок не применился: что не встало (`why`) и текст системы (`detail`, без значений)."""

    def __init__(self, why: NotReturned, detail: str = "") -> None:
        super().__init__(why)
        self.why: NotReturned = why
        self.detail = sys_text(detail)


def _detail(e: HostRefused | ApiError) -> str:
    if isinstance(e, HostRefused):
        return e.refusal.detail
    return str(e.data.get("field") or e.data.get("why") or e.name)


def _saved(now: Saved, items: Items) -> Saved:
    fw = items.fw
    extra = tuple(fw[block.FW_EXTRA].split()) if block.FW_EXTRA in fw else now.admin_extra
    allow = tuple(fw[block.FW_ALLOW].split()) if block.FW_ALLOW in fw else now.allow
    on = fw[block.FW_FILTER] == "1" if block.FW_FILTER in fw else now.filter
    return Saved(admin_extra=extra, filter=on, allow=allow)


def apply(ctx: Ctx, items: Items) -> tuple[KeepGroup, ...]:
    """Применить блок; ответ — группы, которые он изменил. Не встало — `NotApplied`, записанное возвращено."""
    try:
        saved_was = ctx.ssh.saved()
        groups = block.differs(block.collect(ctx), items)
        fw_changed = ctx.ssh.saved_put(_saved(saved_was, items))
    except (HostRefused, ApiError) as e:
        raise NotApplied("ssh", _detail(e)) from None
    with ctx.store.tx():
        if fw_changed:
            ctx.store.fw_pending_put(True)
        ctx.store.synced_put()
    if fw_changed:
        fw_finish(ctx, throttled=False)
    return groups


def fw_finish(ctx: Ctx, *, throttled: bool = True) -> bool:
    """SSH-доступ из копии записан, а обвязка не перевыставлена (занята или запускается): сразу после записи, иначе
    тактом (общее окно перевыставления). Ответ — перевыставлена ли."""
    if not ctx.store.fw_pending():
        return False
    try:
        got = ctx.host.reassert("keep_fw", throttled=throttled)
    except (HostRefused, ApiError) as e:
        log.info("шлюз: SSH-доступ из копии настроек ждёт перевыставления обвязки: %s", e)
        return False
    if got.state != "done":
        log.info("шлюз: SSH-доступ из копии настроек ждёт перевыставления обвязки: %s %s", got.state, got.why)
        return False
    with ctx.store.tx():
        ctx.store.fw_pending_put(False)
    return True


def _at(ctx: Ctx, raw: object) -> dict[str, object]:
    """Дата копии полем события: момент с поясом; не разобрать или пусто — поля нет."""
    try:
        return {"at": str(ctx.clock.moment(ctx.clock.parse(str(raw))))} if isinstance(raw, str) and raw else {}
    except ValueError:
        return {}


def traffic_in(ctx: Ctx, raw: Json) -> None:
    """Счёт линка за месяц из ответа сервера (`keep_back`, `keep_none`) — расход места, а не настройка: переносится
    сразу, при любом исходе блока (один раз на месяц решает `gw.host`)."""
    traffic = keep.traffic_clean(raw)
    if traffic is None:
        return
    try:
        ctx.host.month_merge(traffic.month, Bytes(traffic.rx), Bytes(traffic.tx))
    except (HostRefused, ApiError) as e:
        log.warning("шлюз: счёт линка из копии не перенесён: %s", e)


def back_in(ctx: Ctx, body: Body) -> Action:
    """`keep_back`: `send` — отправить своё (после применения или без него); `wait` — блок не собран или применение
    не удалось: своё не шлётся."""
    raw_why = body.get("why")
    why: Why = cast(Why, raw_why) if isinstance(raw_why, str) and raw_why in KEEP_WHY else "device"
    items = keep.clean(body.get("items"))
    traffic_in(ctx, body.get("traffic"))
    try:
        mine = keep.print_(block.collect(ctx))
    except (HostRefused, ApiError) as e:
        log.info("шлюз: блок копии настроек не собран — своё не шлём: %s", e)
        return "wait"
    if keep.print_(items) == mine:
        with ctx.store.tx():
            ctx.store.synced_put()
        return "send"
    if why == "same" and not block.fresh(ctx, mine):
        log.info("шлюз: блок копии этой машины не применён — настройки поправлены здесь, своё уходит серверу")
        with ctx.store.tx():
            ctx.store.synced_put()
        return "send"
    try:
        groups = apply(ctx, items)
    except NotApplied as e:
        fields: dict[str, object] = {"reason": e.why}
        if e.detail:
            fields["os"] = sys_text(e.detail, OS_TEXT_MAX)
        ctx.events.emit(ev.evt_backup_gateway_settings_not_returned, "", fields)
        return "wait"                                     # единственная копия блока — на сервере; повтор — новой сессией
    ctx.events.emit(ev.evt_backup_gateway_settings_returned, "", {"groups": list(groups), **_at(ctx, body.get("at"))})
    return "send"


__all__ = ["Action", "NotApplied", "apply", "back_in", "fw_finish", "traffic_in"]
