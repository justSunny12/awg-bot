"""follow.py — шаг такта монитора: порт sshd как факт, таблица обвязки за ним, наборы с динамикой, проверки
группы `ssh`.

sshd слушает не тот порт, что в `firewall.env`, — порт записывается и обвязка перевыставляется сразу (одно
событие, не серия), о смене говорится один раз на значение (отметка `port_seen`), владелец конфига — кодом (OMV,
иная программа, правка мимо агента); не узнать — никого не называем. Пустой файл и порт 22 — первый такт после
установки: таблица и так на 22, перевыставление лишнее. Файл верный, а таблица держит другой порт (прошлое
перевыставление не прошло) — повтор не чаще `RETRY_S`. Обвязки нет (юнит снят) — ничего не пишется.

Порт sshd не удалось узнать — ничего не пишется и не перевыставляется (ни файл, ни отметка, ни наборы), события
нет, проверка `ssh_port` — `ok=None` с пояснением `unread`; «не узнать» — не «sshd не запущен».
"""
from __future__ import annotations

import logging
from typing import Final

from awgbot.agent.gw.host.model import Table
from awgbot.agent.gw.mon.model import Check, Note
from awgbot.agent.gw.sshaccess import sets
from awgbot.agent.gw.sshaccess.ctx import Ctx, held_port, owner_kind
from awgbot.agent.gw.sshaccess.model import Followed
from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.sshaccess.model import OwnerKind
from awgbot.core.fw.model import GwLocal
from awgbot.proto import events as ev
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Port

log = logging.getLogger("awgbot.agent.gw.sshaccess")

RETRY_S: Final = 10 * 60                         # повтор перевыставления, пока таблица не на порту sshd
FIRST_PORT: Final = 22


def follow(ctx: Ctx, table: Table | None) -> tuple[Followed | None, tuple[Check, ...]]:
    with ctx.lock:
        local = ctx.host.local()
        try:
            listening = list(ctx.host.listening())
        except HostRefused as e:
            log.warning("шлюз: порт sshd не прочитан: %s", e)
            return None, (Check("ssh_port", None, "ssh", note=Note("unread")),) + _filter_check(local, table, None)
        port = held_port(listening, local) if listening else None
        if not ctx.gwhost.plumbing().installed:
            return None, _checks(local, table, port)
        followed: Followed | None = None
        if port is not None:
            cur = local.ssh_port
            if cur is None or int(cur) != port:
                followed, table = _move(ctx, cur, port, table)
                local = ctx.host.local()
            elif table is not None and _held(table) is not None and not _on(table, port) \
                    and ctx.monotonic() - ctx.last_reassert >= RETRY_S:
                _retry(ctx, table, port)
                table = None                       # таблица переставлена — снимок устарел
        sets.sync(ctx, local, table)
        return followed, _checks(local, table, port)


def _move(ctx: Ctx, cur: Port | None, port: int, table: Table | None) -> tuple[Followed | None, Table | None]:
    try:
        ctx.host.local_put(GwLocal(ssh_port=Port(port)))
    except HostRefused as e:
        log.warning("шлюз: порт sshd в firewall.env не записан: %s", e)
        return None, table
    ok = True
    if cur is not None or port != FIRST_PORT:
        try:
            got = ctx.reassert("ssh_port")
            ok = got.state == "done"
            if not ok:
                log.warning("шлюз: перевыставление после смены порта sshd: %s %s", got.state, got.why)
        except (HostRefused, ApiError) as e:
            ctx.last_reassert = ctx.monotonic()
            ok = False
            log.warning("шлюз: перевыставление после смены порта sshd: %s", e)
        table = None
    if cur is None:
        with ctx.store.tx():
            ctx.store.port_seen_put(port)
        return None, table
    if ctx.store.port_seen() == str(port):
        return None, table
    ctx.owner_forget()                             # порт сменил, возможно, новый владелец
    owner = _owner(ctx)
    before = int(cur)
    fields: dict[str, object] = {"before": before, "after": port}
    if owner is not None:
        fields["owner"] = owner
    with ctx.store.tx():
        ctx.store.port_seen_put(port)
        ctx.events.emit(ev.evt_gateway_ssh_port_followed, "followed" if ok else "reassert_failed", fields)
    return Followed(before=Port(before), after=Port(port), ok=ok, owner=owner or "none"), table


def _owner(ctx: Ctx) -> OwnerKind | None:
    try:
        return owner_kind(str(ctx.host.owner().kind))
    except HostRefused as e:
        log.warning("шлюз: владелец конфига sshd не прочитан: %s", e)
        return None


def _retry(ctx: Ctx, table: Table, port: int) -> None:
    try:
        got = ctx.reassert("ssh_port")
        log.warning("шлюз: таблица держит порт %s, sshd на %s — перевыставление: %s", _held(table), port, got.state)
    except (HostRefused, ApiError) as e:
        ctx.last_reassert = ctx.monotonic()
        log.warning("шлюз: таблица держит порт %s, sshd на %s — перевыставление не прошло: %s", _held(table), port, e)


def _held(table: Table) -> int | None:
    return int(table.ssh_ports[0]) if table.ssh_ports else None


def _on(table: Table, port: int) -> bool:
    """Правила про SSH в таблице держат порт sshd."""
    return bool(table.ssh_ports) and all(int(p) == port for p in table.ssh_ports)


def _checks(local: GwLocal, table: Table | None, port: int | None) -> tuple[Check, ...]:
    """Таблица держит порт sshd; фильтр снаружи (если включён) стоит. sshd не запущен (в OMV — штатно) — строка
    панели это показывает, в «🩺 Здоровье» строка не идёт и не считается (`off`)."""
    out: list[Check] = []
    if port is None:
        out.append(Check("ssh_port", None, "ssh", off=True, note=Note("sshd_down")))
    elif table is not None and table.present:
        ok = _on(table, port)
        out.append(Check("ssh_port", ok, "ssh", note=None if ok else Note("not_on_port", number=port)))
    return tuple(out) + _filter_check(local, table, port)


def _filter_check(local: GwLocal, table: Table | None, port: int | None) -> tuple[Check, ...]:
    """Фильтр включён — переход на `ssh_in` стоит и держит порт sshd (не узнан или не запущен — порт таблицы)."""
    if not local.ssh_filter or table is None or not table.present:
        return ()
    if "ssh_in" not in table.chains:
        return (Check("ssh_filter", False, "ssh", note=Note("no_filter_chain")),)
    ok = table.ssh_filter and (port is None or _on(table, port))
    return (Check("ssh_filter", ok, "ssh", note=None if ok else Note("missing", names=("ssh_in",))),)


__all__ = ["RETRY_S", "follow"]
