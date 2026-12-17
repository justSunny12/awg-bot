"""block.py — блок копии настроек шлюза: сбор чтением владельца, группы для человека, счёт линка, поля привета.

Что знает только шлюз: SSH-доступ (`gw.sshaccess.saved()`: адреса администратора сверх присланных, фильтр снаружи,
список адресов; порт — факт устройства, адреса имён — факт резолвера: в блок не едут) и месячный счёт линка (факт,
не настройка: в отпечаток не входит). Настройки наблюдения и почта в блок не едут: их задаёт сервер документом.

Чистая установка: отметка первого запуска от установщика есть, блок ни разу не уходил и не применялся, и человек
не правил ни одного ключа блока (отпечаток — тот, что был при первой установке).
"""
from __future__ import annotations

import logging
from typing import Final, Mapping

from awgbot.agent.gw.join.model import OPEN
from awgbot.agent.gw.keep.ctx import Ctx
from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.wire.gwchan import keep
from awgbot.agent.wire.gwchan.keep import Items, KeepGroup, Traffic
from awgbot.agent.wire.gwchan.kinds import HelloPart, Json
from awgbot.proto.errors import ApiError

log = logging.getLogger("awgbot.agent.gw.keep")

FW_EXTRA, FW_FILTER, FW_ALLOW = keep.FW_KEYS
# группа ключа для человека (слова — у показа)
GROUPS: Final[tuple[tuple[KeepGroup, str], ...]] = (
    ("ssh_tunnel", FW_EXTRA), ("ssh_filter", FW_FILTER), ("ssh_allow", FW_ALLOW))


def collect(ctx: Ctx) -> Items:
    """Блок по стоящему. Владелец не ответил (служба хоста, чтение) — отказ: «не знаю» не превращается в пустое."""
    saved = ctx.ssh.saved()
    fw: dict[str, Json] = {FW_EXTRA: " ".join(str(a) for a in saved.admin_extra),
                           FW_FILTER: "1" if saved.filter else "0", FW_ALLOW: " ".join(str(a) for a in saved.allow)}
    return keep.clean({"fw": fw})


def differs(a: Items, b: Items) -> tuple[KeepGroup, ...]:
    """Группы, в которых `b` изменил бы `a` (ключи, которых в `b` нет, не в счёт — их применение не трогает), — в
    порядке `GROUPS`."""
    return tuple(name for name, key in GROUPS if key in b.fw and a.fw.get(key) != b.fw[key])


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
        return ctx.join.phase() in OPEN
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


__all__ = ["GROUPS", "collect", "differs", "first_start", "fresh", "hello", "is_new",
           "joining", "note_base", "traffic_now"]
