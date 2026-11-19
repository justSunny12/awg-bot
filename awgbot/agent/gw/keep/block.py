"""block.py — блок копии настроек шлюза: сбор чтениями владельцев, группы для человека, счёт линка, поля привета.

Что знает только шлюз: настройки с признаком `keep` (`settings.kept()` — перечень объявлениями владельцев),
SSH-доступ (`gw.sshaccess.saved()`: адреса администратора сверх присланных, фильтр снаружи, список адресов; порт —
факт устройства, адреса имён — факт резолвера: в блок не едут), своя почта — только с памяткой «оставить своё»
(ящик с сервера сервер и так знает) — и месячный счёт линка (факт, не настройка: в отпечаток не входит).

Чистая установка: отметка первого запуска от установщика есть, блок ни разу не уходил и не применялся, и человек
не правил ни одного ключа блока (отпечаток — тот, что был при первой установке).
"""
from __future__ import annotations

import json
import logging
from typing import Final, Mapping

from awgbot.agent.gw.keep.ctx import Ctx
from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.wire.gwchan import keep
from awgbot.agent.wire.gwchan.keep import Items, KeepGroup, Traffic
from awgbot.agent.wire.gwchan.kinds import HelloPart, Json
from awgbot.proto.errors import ApiError

log = logging.getLogger("awgbot.agent.gw.keep")

JOINING: Final = ("pairing", "accepted", "linked")
FW_EXTRA, FW_FILTER, FW_ALLOW = keep.FW_KEYS
# группа ключа для человека (слова — у показа); ключ, объявленный позже, — по началу имени
GROUPS: Final[tuple[tuple[KeepGroup, tuple[str, ...]], ...]] = (
    ("notices", ("notifications.email_fallback",)),
    ("quiet", ("quiet_hours.quiet_hours_enabled", "quiet_hours.quiet_hours_start", "quiet_hours.quiet_hours_end")),
    ("loads", ("resource_alerts.enabled", "resource_alerts.thresholds_percent.cpu",
               "resource_alerts.thresholds_percent.ram", "resource_alerts.thresholds_percent.disk",
               "app.gateway.temp_alert_c")),
    ("monitor", ("app.monitoring.alert_streak", "app.gateway.monitor_minutes", "app.gateway.handshake_max_age",
                 "app.gateway.link_alert_loud")),
    ("ssh_tunnel", ("fw:" + FW_EXTRA,)),
    ("ssh_filter", ("fw:" + FW_FILTER,)),
    ("ssh_allow", ("fw:" + FW_ALLOW,)),
    ("mail", ("mail",)),
)
_PREFIX: Final[tuple[tuple[str, KeepGroup], ...]] = (
    ("quiet_hours.", "quiet"), ("resource_alerts.", "loads"), ("notifications.", "notices"))


def collect(ctx: Ctx) -> Items:
    """Блок по стоящему. Владелец не ответил (служба хоста, чтение) — отказ: «не знаю» не превращается в пустое."""
    conf: dict[str, Json] = {}
    for item in ctx.kept.kept():
        try:
            conf[str(item.key)] = json.loads(item.value)
        except ValueError:
            continue
    saved = ctx.ssh.saved()
    fw = {FW_EXTRA: " ".join(str(a) for a in saved.admin_extra), FW_FILTER: "1" if saved.filter else "0",
          FW_ALLOW: " ".join(str(a) for a in saved.allow)}
    mail: dict[str, Json] | None = None
    memo = ctx.cfg.declined("mail")
    acc = ctx.mail.secret() if memo else None
    if acc is not None:
        mail = {"login": str(acc.login), "password": str(acc.password), "imap_host": str(acc.imap_host),
                "imap_port": int(acc.imap_port), "smtp_host": str(acc.smtp_host), "smtp_port": int(acc.smtp_port),
                "keep": str(memo)}
    plain: dict[str, Json] = {"conf": conf, "fw": {k: v for k, v in fw.items()}, "mail": mail}
    return keep.clean(plain)


def group_of(key: str) -> KeepGroup:
    for name, keys in GROUPS:
        if key in keys:
            return name
    return next((g for p, g in _PREFIX if key.startswith(p)), "monitor")


def differs(a: Items, b: Items) -> tuple[KeepGroup, ...]:
    """Группы, в которых `b` изменил бы `a` (ключи, которых в `b` нет, не в счёт — их применение не трогает), — в
    порядке `GROUPS`."""
    mine = a.conf                                         # ключи блока настроек (словарь блока, не настройки модуля)
    hit: set[KeepGroup] = {group_of(k) for k, v in b.conf.items() if mine.get(k) != v}
    hit |= {group_of("fw:" + k) for k, v in b.fw.items() if a.fw.get(k) != v}
    if b.mail is not None and dict(a.mail or {}) != dict(b.mail):
        hit.add("mail")
    return tuple(name for name, _ in GROUPS if name in hit)


def traffic_now(ctx: Ctx) -> Traffic | None:
    """Счёт месяца линка по последнему такту; месяца нет (такта не было) — `None`."""
    try:
        link = ctx.host.link()
    except (HostRefused, ApiError):
        return None
    return keep.Traffic(month=link.month, rx=int(link.month_rx), tx=int(link.month_tx)) if link.month else None


def first_start(ctx: Ctx) -> bool:
    try:
        return ctx.join.first_start() is not None
    except (HostRefused, ApiError):
        return False


def note_base(ctx: Ctx, digest: str) -> None:
    """Первая установка: запомнить блок по умолчанию — по нему видно, правил ли человек что-то до первой сессии.
    Отметку первого запуска сопряжение ставит при своём конце — тогда же и мерило."""
    if digest and not ctx.store.base() and first_start(ctx):
        with ctx.store.tx():
            ctx.store.base_put(digest)


def is_new(ctx: Ctx) -> bool:
    """Новая установка, ни разу не синхронизированная с сервером."""
    return first_start(ctx) and not ctx.store.synced()


def fresh(ctx: Ctx, digest: str) -> bool:
    """Новая установка, в которой человек ничего из блока не правил."""
    return is_new(ctx) and ctx.store.base() == digest


def joining(ctx: Ctx) -> bool:
    try:
        return ctx.join.phase() in JOINING
    except (HostRefused, ApiError):
        return False


def hello(ctx: Ctx) -> Mapping[HelloPart, Json]:
    """Поля привета: отпечаток блока и чистота установки — сервер решает, вернуть ли блок. В сопряжении (до конца —
    установка ещё не «новая») и когда блок не собрался, полей нет: копией в этой сессии не обмениваются."""
    if joining(ctx):
        return {}
    try:
        digest = keep.print_(collect(ctx))
    except (HostRefused, ApiError) as e:
        log.info("шлюз: блок копии настроек не собран — копией в этой сессии не обмениваемся: %s", e)
        return {}
    note_base(ctx, digest)
    return {"keep_hash": digest, "keep_new": is_new(ctx), "keep_fresh": fresh(ctx, digest)}


__all__ = ["GROUPS", "JOINING", "collect", "differs", "first_start", "fresh", "group_of", "hello", "is_new",
           "joining", "note_base", "traffic_now"]
