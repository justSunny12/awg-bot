"""back.py — блок с сервера (`keep_back`): применение, вопрос человеку, файервол из копии.

Сервер возвращает блок того же устройства на чистой установке — применяется молча (итог событием); другого
устройства, после восстановления сервера или поправленной руками новой установке — вопросом на шлюзе. Сбой
применения ничего не теряет: своё серверу не уходит (единственная копия блока — на сервере), вопрос остаётся,
записанное возвращается к прежнему.

Порядок записи — от того, что возвращается целиком: SSH-доступ (все значения проверяются до первой записи, прежнее —
одним вызовом обратно), ящик (прежний на место или прочь), настройки (`settings.kept_put` откатывает частично
записанное сам); памятка «оставить своё» почты — последней. Перевыставление обвязки после SSH-доступа — сразу,
занято — тактом.
"""
from __future__ import annotations

import json
import logging
from typing import Literal, Mapping, cast

from awgbot.agent.gw.keep import block
from awgbot.agent.gw.keep.ctx import Ctx
from awgbot.agent.gw.keep.model import NotReturned, Why
from awgbot.agent.gw.sshaccess.model import Saved
from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.notify.mail.model import Draft
from awgbot.agent.settings.model import Kept
from awgbot.agent.wire.gwchan import keep
from awgbot.agent.wire.gwchan.keep import Items, KeepGroup
from awgbot.agent.wire.gwchan.kinds import KEEP_WHY, Body
from awgbot.agent.wire.gwchan.link import clean_hex
from awgbot.agent.gw.ask.model import CloseHow, Section
from awgbot.proto import events as ev
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Bytes, Port, sys_text

log = logging.getLogger("awgbot.agent.gw.keep")

Action = Literal["send", "ask", "wait"]


class NotApplied(Exception):
    """Блок не применился: что не встало (`why`) и текст системы (`detail`, без значений)."""

    def __init__(self, why: NotReturned, detail: str = "") -> None:
        super().__init__(why)
        self.why: NotReturned = why
        self.detail = sys_text(detail)


def section_of(why: object) -> Section:
    """Раздел вопроса: после восстановления сервера — `keep`, с этой же машины — `keep_same`, иначе — `keep_dev`."""
    return "keep" if why == "restore" else "keep_same" if why == "same" else "keep_dev"


def ask_drop(ctx: Ctx, how: CloseHow) -> bool:
    """Висящий вопрос снять (серверу предлагать нечего или ответили); ответ — был ли."""
    if not ctx.store.ask():
        return False
    with ctx.store.tx():
        asked = ctx.store.ask()
        if not asked:
            return False
        ctx.store.ask_put(None)
        ctx.ask.closed(section_of(asked.get("why")), how)
    return True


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


def _draft(m: Mapping[str, object]) -> Draft:
    def port(key: str, dflt: int) -> Port:
        v = m.get(key)
        return Port(v if isinstance(v, int) and not isinstance(v, bool) else dflt)
    return Draft(login=str(m.get("login") or ""), password=str(m.get("password") or ""),
                 imap_host=str(m.get("imap_host") or ""), imap_port=port("imap_port", 993),
                 smtp_host=str(m.get("smtp_host") or ""), smtp_port=port("smtp_port", 587))


def apply(ctx: Ctx, items: Items) -> tuple[KeepGroup, ...]:
    """Применить блок; ответ — группы, которые он изменил. Не встало — `NotApplied`, записанное возвращено."""
    try:
        now = block.collect(ctx)
        saved_was = ctx.ssh.saved()
        mail_was = ctx.mail.secret()
    except (HostRefused, ApiError) as e:
        raise NotApplied("settings", _detail(e)) from None
    groups = block.differs(now, items)
    try:
        fw_changed = ctx.ssh.saved_put(_saved(saved_was, items))
    except (HostRefused, ApiError) as e:
        raise NotApplied("ssh", _detail(e)) from None
    mail = dict(items.mail) if items.mail is not None else None
    try:
        if mail is not None:
            ctx.mail.put(_draft(mail))
    except (HostRefused, ApiError) as e:
        _undo(ctx, saved_was if fw_changed else None, None, False)
        raise NotApplied("mail", _detail(e)) from None
    standing = now.conf                                   # ключи нынешнего блока (словарь блока, не настройки модуля)
    conf = [Kept(key=k, value=json.dumps(v, ensure_ascii=False)) for k, v in items.conf.items() if standing.get(k) != v]
    failed = ""
    if conf:
        try:
            failed = ctx.kept.kept_put(conf).failed
        except (HostRefused, ApiError) as e:
            failed = _detail(e) or "settings"
    if failed:
        _undo(ctx, saved_was if fw_changed else None, mail_was, mail is not None)
        raise NotApplied("settings", failed)
    if mail is not None:
        ctx.cfg.declined_put("mail", str(mail.get("keep") or ""))
    with ctx.store.tx():
        if fw_changed:
            ctx.store.fw_pending_put(True)
        ctx.store.synced_put()
    if fw_changed:
        fw_finish(ctx, throttled=False)
    return groups


def _undo(ctx: Ctx, saved: Saved | None, mail_was: Draft | None, mail_put: bool) -> None:
    """Откат частично применённого блока: ящик — к прежнему (не было — прочь), SSH-доступ — к прежнему."""
    if mail_put:
        try:
            if mail_was is not None:
                ctx.mail.put(mail_was)
            else:
                ctx.mail.forget()
        except (HostRefused, ApiError) as e:
            log.warning("шлюз: откат ящика из копии настроек не удался: %s", e)
    if saved is not None:
        try:
            ctx.ssh.saved_put(saved)
        except (HostRefused, ApiError) as e:
            log.warning("шлюз: откат SSH-доступа из копии настроек не удался: %s", e)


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


def back_in(ctx: Ctx, body: Body) -> Action:
    """`keep_back`: `send` — отправить своё (после применения или без него); `ask` — вопрос человеку; `wait` —
    вопрос уже висит по тому же блоку или применение не удалось: своё не шлётся."""
    raw_why = body.get("why")
    why: Why = cast(Why, raw_why) if isinstance(raw_why, str) and raw_why in KEEP_WHY else "device"
    items = keep.clean(body.get("items"))
    digest = clean_hex(body.get("hash"), 16)
    traffic = keep.traffic_clean(body.get("traffic"))
    if why in ("same", "device") and traffic is not None:
        try:                                              # расход линка за месяц — переносится сразу
            ctx.host.month_merge(traffic.month, Bytes(traffic.rx), Bytes(traffic.tx))
        except (HostRefused, ApiError) as e:
            log.warning("шлюз: счёт линка из копии не перенесён: %s", e)
    try:
        mine = keep.print_(block.collect(ctx))
    except (HostRefused, ApiError) as e:
        log.info("шлюз: блок копии настроек не собран — своё не шлём: %s", e)
        return "wait"
    if keep.print_(items) == mine:
        with ctx.store.tx():
            ctx.store.synced_put()
        ask_drop(ctx, "server")
        return "send"
    if why == "same" and block.fresh(ctx, mine):
        try:
            groups = apply(ctx, items)
        except NotApplied as e:
            fields: dict[str, object] = {"reason": e.why}
            if e.detail:
                fields["os"] = e.detail
            ctx.events.emit(ev.evt_backup_gateway_settings_not_returned, "", fields)
            return "wait"                                 # единственная копия блока — на сервере; повтор — новой сессией
        ctx.events.emit(ev.evt_backup_gateway_settings_returned, "", {"groups": list(groups), **_at(ctx, body.get("at"))})
        return "send"
    if ctx.store.answered() == digest:
        return "send"                                     # на этот блок уже ответили — своё серверу
    rec = {"why": why, "at": str(body.get("at") or "")[:40], "from": str(body.get("from") or "")[:40],
           "other": body.get("other") is True, "hash": digest,
           "items": {"conf": dict(items.conf), "fw": dict(items.fw),
                     "mail": dict(items.mail) if items.mail is not None else None}}
    with ctx.store.tx():
        held = ctx.store.ask()
        ctx.store.ask_put(rec)
        if held and held.get("hash") == digest and held.get("why") == why:
            return "wait"                                 # тот же вопрос уже висит — молча обновлён
        ctx.ask.asked(section_of(why))                    # вопрос другого вида снимает прежний
    return "ask"


__all__ = ["Action", "NotApplied", "apply", "ask_drop", "back_in", "fw_finish", "section_of"]
