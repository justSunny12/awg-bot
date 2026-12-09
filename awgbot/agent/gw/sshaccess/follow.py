"""follow.py — шаг такта монитора: порт sshd как факт, таблица обвязки за ним, наборы с динамикой, проверки
группы `ssh`.

sshd слушает не тот порт, что в `firewall.env`, — порт записывается и обвязка перевыставляется сразу (одно
событие, не серия), о смене говорится один раз на значение (отметка `port_seen`), владелец конфига — кодом (OMV,
иная программа, правка мимо агента); не узнать — никого не называем. Пустой файл и порт 22 — первый такт после
установки: таблица и так на 22, перевыставление лишнее. Файл верный, а таблица держит другой порт (прошлое
перевыставление не прошло) — повтор не чаще `RETRY_S`. Обвязки нет (юнит снят) — ничего не пишется.

Идёт смена порта (запись `port_change` стоит; доводит её такт `gw.sshaccess.change`) — файл и таблица уже на
новом порту, sshd ещё нет: порт не пишется и не перевыставляется (следовать за sshd значило бы вернуть таблицу
посреди смены), проверка `ssh_port` — «перевыставится сама» (`heal`), наборы сверяются как обычно.

Порт sshd не удалось узнать — ничего не пишется и не перевыставляется (ни файл, ни отметка, ни наборы), события
нет, проверка `ssh_port` — `ok=None` с пояснением `unread`; «не узнать» — не «sshd не запущен».

Проверки судят по таблице, которую снял такт монитора (второго чтения нет); установлена ли обвязка, строки юнита,
пир линка и подсети локальной сети — из того же обхода (`Probe`): своих чтений юнита и пира в такте у шага нет. Если шаг сам перевыставил обвязку и
скрипт доработал, снимок старше таблицы: о порту и фильтре он уже ничего не говорит — проверка `ok=None` с
пометкой «перевыставится сама» (`heal`), а не «не на порту» по снимку до перевыставления; правду покажет следующий
такт. Перевыставление не прошло — таблица прежняя, и снимок судит как обычно. Наборы после любой попытки
перевыставления сверяются без снимка (скрипт мог их переписать).

Настройка фильтра — намерение человека, таблицу к ней сводит такт: фильтр выключен, а переход на `ssh_in` в таблице
стоит, или включён, цепочка есть, а перехода нет (перевыставление при включении или выключении не дошло — исход не
узнан, служба хоста упала посреди), — перевыставление поводом `ssh_filter` общим окном такта. Цепочки `ssh_in` нет
(обвязка прежнего образца) — повода нет: перевыставление её не создаст.
"""
from __future__ import annotations

import logging
from typing import Final

from awgbot.agent.gw.host.model import Probe, Table
from awgbot.agent.gw.mon.model import Check, Note
from awgbot.agent.gw.sshaccess import sets
from awgbot.agent.gw.sshaccess.ctx import Ctx, around_of, held_port, owner_kind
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


def follow(ctx: Ctx, probe: Probe) -> tuple[Followed | None, tuple[Check, ...]]:
    table = probe.table
    with ctx.lock:
        local = ctx.host.local()
        try:
            listening = list(ctx.host.listening())
        except HostRefused as e:
            log.warning("шлюз: порт sshd не прочитан: %s", e)
            return None, (Check("ssh_port", None, "ssh", note=Note("unread")),) + _filter_check(local, table, None)
        port = held_port(listening, local) if listening else None
        if not probe.plumbing.installed:
            return None, _checks(local, table, port)
        if ctx.store.change():
            sets.sync(ctx, local, around_of(probe), table)
            # таблица впереди sshd по построению: фильтр судится по таблице, без порта sshd
            return None, (Check("ssh_port", None, "ssh", heal=True),) + _filter_check(local, table, None)
        followed: Followed | None = None
        tried: bool | None = None                  # перевыставлял ли шаг обвязку: None — нет, иначе — удалось ли
        if port is not None:
            cur = local.ssh_port
            if cur is None or int(cur) != port:
                followed, tried = _move(ctx, cur, port)
                local = ctx.host.local()
            elif table is not None and table_ports(table) and not _on(table, port) \
                    and ctx.monotonic() - ctx.last_reassert >= RETRY_S:
                tried = _retry(ctx, table, port)
        if tried is None and _filter_drift(local, table):
            tried = _refilter(ctx)
        sets.sync(ctx, local, around_of(probe), table if tried is None else None)
        return followed, _checks(local, table, port, reasserted=tried is True)


def _move(ctx: Ctx, cur: Port | None, port: int) -> tuple[Followed | None, bool | None]:
    """Записать порт sshd и перевыставить обвязку. Ответ — что последовало и исход перевыставления (`None` — не
    перевыставляли: файл не записан либо первый такт на порту 22)."""
    try:
        ctx.host.local_put(GwLocal(ssh_port=Port(port)))
    except HostRefused as e:
        log.warning("шлюз: порт sshd в firewall.env не записан: %s", e)
        return None, None
    ok = True
    tried: bool | None = None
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
        tried = ok
    if cur is None:
        with ctx.store.tx():
            ctx.store.port_seen_put(port)
        return None, tried
    if ctx.store.port_seen() == str(port):
        return None, tried
    ctx.owner_forget()                             # порт сменил, возможно, новый владелец
    owner = _owner(ctx)
    before = int(cur)
    fields: dict[str, object] = {"before": before, "after": port}
    if owner is not None:
        fields["owner"] = owner
    with ctx.store.tx():
        ctx.store.port_seen_put(port)
        ctx.events.emit(ev.evt_gateway_ssh_port_followed, "followed" if ok else "reassert_failed", fields)
    return Followed(before=Port(before), after=Port(port), ok=ok, owner=owner), tried


def _owner(ctx: Ctx) -> OwnerKind | None:
    try:
        return owner_kind(str(ctx.host.owner().kind))
    except HostRefused as e:
        log.warning("шлюз: владелец конфига sshd не прочитан: %s", e)
        return None


def _retry(ctx: Ctx, table: Table, port: int) -> bool:
    """Таблица не на порту sshd при верном файле — перевыставить ещё раз. Ответ — удалось ли."""
    try:
        got = ctx.reassert("ssh_port")
        log.warning("шлюз: таблица держит порт %s, sshd на %s — перевыставление: %s", _held(table), port, got.state)
        return got.state == "done"
    except (HostRefused, ApiError) as e:
        ctx.last_reassert = ctx.monotonic()
        log.warning("шлюз: таблица держит порт %s, sshd на %s — перевыставление не прошло: %s", _held(table), port, e)
        return False


def _filter_drift(local: GwLocal, table: Table | None) -> bool:
    """Таблица фильтрует не так, как велит настройка (по снимку такта, второго чтения нет)."""
    if table is None or not table.present:
        return False
    on = bool(local.ssh_filter)
    return table.ssh_filter != on and (not on or "ssh_in" in table.chains)


def _refilter(ctx: Ctx) -> bool | None:
    """Свести таблицу к настройке фильтра — общим окном такта. Ответ — исход (`None` — не перевыставляли: рано или
    занято)."""
    try:
        got = ctx.reassert("ssh_filter", throttled=True)
    except (HostRefused, ApiError) as e:
        log.warning("шлюз: фильтр SSH не сведён к настройке: %s", e)
        return None
    if got.state == "throttled":
        return None
    if got.state != "done":
        log.warning("шлюз: фильтр SSH не сведён к настройке: %s %s", got.state, got.why)
    return got.state == "done"


def table_ports(table: Table) -> tuple[int, ...]:
    """Порты SSH в правилах таблицы обвязки — единственное место, которое знает форму `Table.ssh_ports`."""
    return tuple(int(p.port) for p in table.ssh_ports)


def _held(table: Table) -> int | None:
    ports = table_ports(table)
    return ports[0] if ports else None


def _on(table: Table, port: int) -> bool:
    """Правила про SSH в таблице держат порт sshd."""
    ports = table_ports(table)
    return bool(ports) and all(p == port for p in ports)


def _checks(local: GwLocal, table: Table | None, port: int | None, *,
            reasserted: bool = False) -> tuple[Check, ...]:
    """Таблица держит порт sshd; фильтр снаружи (если включён) стоит. sshd не запущен (в OMV — штатно) — строка
    панели это показывает, в «🩺 Здоровье» строка не идёт и не считается (`off`). Шаг сам перевыставил обвязку —
    снимок старше таблицы: проверки «перевыставится сама», без суждения по снимку."""
    out: list[Check] = []
    if port is None:
        out.append(Check("ssh_port", None, "ssh", off=True, note=Note("sshd_down")))
    elif table is not None and table.present:
        if reasserted:
            out.append(Check("ssh_port", None, "ssh", heal=True))
        else:
            ok = _on(table, port)
            out.append(Check("ssh_port", ok, "ssh", note=None if ok else Note("not_on_port", number=port)))
    return tuple(out) + _filter_check(local, table, port, reasserted=reasserted)


def _filter_check(local: GwLocal, table: Table | None, port: int | None, *,
                  reasserted: bool = False) -> tuple[Check, ...]:
    """Фильтр включён — переход на `ssh_in` стоит и держит порт sshd (не узнан или не запущен — порт таблицы)."""
    if not local.ssh_filter or table is None or not table.present:
        return ()
    if reasserted:
        return (Check("ssh_filter", None, "ssh", heal=True),)
    if "ssh_in" not in table.chains:
        return (Check("ssh_filter", False, "ssh", note=Note("no_filter_chain")),)
    ok = table.ssh_filter and (port is None or _on(table, port))
    return (Check("ssh_filter", ok, "ssh", note=None if ok else Note("missing", names=("ssh_in",))),)


__all__ = ["RETRY_S", "follow", "table_ports"]
