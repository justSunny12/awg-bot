"""entry.py — исполнение половины «вход» общего договора `firewall.Inbound` на шлюзе: фильтр снаружи и список.

Отличия от сервера (на экран не выходят): проб нет — сужение списка сразу; пересекающиеся записи схлопываются в
покрывающую сеть внутри семейства (nft не примет набор с пересечениями); фильтр включается и выключается
перевыставлением обвязки (переход на цепочку `ssh_in` рендерит скрипт): цепочки нет в таблице последнего обхода —
`failed{why: old_plumbing}`, таблицы обвязки нет вовсе — `failed{why: no_plumbing}`, таблицу последний такт не прочитал —
живое чтение `gw.host.table()` (`Ctx.plumbing_kind`),
не прочиталась и им — отказ общей формы службы хоста (`fw.gw_table`); перевыставление не уложилось в срок —
`failed{why: timeout, on}`, файл оставлен: юнит доработает с ним, и откат файла показал бы «выключен» при фильтре в
таблице; прочий отказ перевыставления — файл возвращён, отказ общей формы службы хоста (`link.gw_reassert`) либо
`busy` как есть. Локальная сеть, сервер и подсети других шлюзов открыты всегда — запереться нельзя, поэтому запрета на
пустой список нет.
"""
from __future__ import annotations

import logging
from typing import Final

from awgbot.agent.firewall.model import (ABSENT, ENTRY, NO_PLUMBING, OLD_PLUMBING, TIMEOUT, Added, Entries, Filter,
                                         Off, Removed, Resolved, Rivals)
from awgbot.agent.gw.sshaccess import nets, sets
from awgbot.agent.gw.sshaccess.ctx import Ctx, allow_of, reassert_refusal, table_port
from awgbot.agent.kernel.host import HostRefused
from awgbot.core.fw.model import GwLocal
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Port

log = logging.getLogger("awgbot.agent.gw.sshaccess")


def checked(entries: list[str]) -> list[str]:
    """Записи по форме, записанным видом, без повторов, в порядке ввода; не по форме — отказ с её родом."""
    out: list[str] = []
    for raw in entries:
        got = nets.shape(raw)
        if got is not None:
            raise ApiError("failed", {"why": ENTRY, "entry": raw, "shape": got})
        val = nets.norm(raw)
        if ":" in val:
            # IPv6 к SSH не пускается никто: запись по форме, но не принята
            raise ApiError("failed", {"why": ENTRY, "entry": raw, "shape": "ipv6"})
        if val not in out:
            out.append(val)
    return out


def _norm(entry: str) -> str:
    """Записанная запись — к виду сравнения; правленная руками не по форме — как есть (убрать её можно тем же
    словом)."""
    try:
        return nets.norm(entry)
    except ValueError:
        return entry


class Entry:
    def __init__(self, ctx: Ctx) -> None:
        self._ctx: Final = ctx

    # ── чтения ───────────────────────────────────────────────────────────────
    def filter(self) -> Filter:
        local = self._ctx.host.local()
        return Filter(enabled=bool(local.ssh_filter), allow=allow_of(local), ssh_port=Port(table_port(local)),
                      open_tcp=[], open_udp=[])

    def enabled(self) -> bool:
        return bool(self._ctx.host.local().ssh_filter)

    def resolved(self) -> Resolved:
        c = self._ctx
        local = c.host.local()
        res = c.resolve(allow_of(local), local)
        tunnel = c.tunnel_nets() or []
        # все адреса списка, как записаны и разрешены; схлопывает пересечения только запись набора (`sets`)
        return Resolved(allow4=list(res.v4),
                        tunnel4=[a for a in res.v4 if nets.inside(a, tunnel)],
                        unresolved=list(res.bad), held=list(res.bad) if res.held else [],
                        open_to_all=False)       # локальная сеть, сервер и соседи открыты всегда — «всем» не бывает

    def rivals(self) -> Rivals:
        try:
            got = self._ctx.host.rivals()
        except HostRefused as e:
            log.warning("шлюз: вторые владельцы правил не прочитаны: %s", e)
            return Rivals(ufw=None, firewalld=None)
        return Rivals(ufw=got.ufw, firewalld=got.firewalld)

    # ── фильтр ───────────────────────────────────────────────────────────────
    def enable(self) -> None:
        c = self._ctx
        with c.lock:
            kind = c.plumbing_kind()
            if kind != "new":                        # цепочки `ssh_in` нет — включать нечего
                raise ApiError("failed", {"why": OLD_PLUMBING if kind == "old" else NO_PLUMBING})
            c.host.local_put(GwLocal(ssh_filter=True))
            try:
                got = c.reassert("ssh_filter")
            except (HostRefused, ApiError):
                self._filter_back(False)
                raise
            if got.state == "timeout":
                raise ApiError("failed", {"why": TIMEOUT, "on": True})
            if got.state != "done":
                self._filter_back(False)
                raise reassert_refusal(got)
            sets.sync(c, c.host.local(), c.around())

    def disable(self) -> Off:
        c = self._ctx
        with c.lock:
            c.host.local_put(GwLocal(ssh_filter=False))
            try:
                got = c.reassert("ssh_filter")
            except (HostRefused, ApiError):
                self._filter_back(True)
                raise
            if got.state == "timeout":
                raise ApiError("failed", {"why": TIMEOUT, "on": False})
            if got.state != "done":
                # таблица фильтрует по-прежнему — файл назад, иначе тумблер показал бы «выключен»
                self._filter_back(True)
                raise reassert_refusal(got)
            return Off(applied=True)

    def _filter_back(self, on: bool) -> None:
        try:
            self._ctx.host.local_put(GwLocal(ssh_filter=on))
        except HostRefused as e:
            log.warning("шлюз: фильтр SSH в firewall.env не возвращён: %s", e)

    # ── список ───────────────────────────────────────────────────────────────
    def allow_add(self, entries: Entries) -> Added:
        new = checked(list(entries))
        c = self._ctx
        with c.lock:
            cur = allow_of(c.host.local())
            cur = nets.merge(cur + [e for e in new if e not in cur])
            c.host.local_put(GwLocal(ssh_allow=tuple(cur)))
            applied = sets.sync(c, c.host.local(), c.around())
        return Added(entries=cur, applied=applied)

    def allow_remove(self, entries: Entries) -> Removed:
        drop = set(checked(list(entries)))
        c = self._ctx
        with c.lock:
            cur = allow_of(c.host.local())
            left = [e for e in cur if _norm(e) not in drop]
            if len(left) == len(cur):
                raise ApiError("failed", {"why": ABSENT})
            c.host.local_put(GwLocal(ssh_allow=tuple(left)))
            applied = sets.sync(c, c.host.local(), c.around())
        return Removed(allow=left, applied=applied)

    # ── порт таблицы ─────────────────────────────────────────────────────────
    def ssh_port_put(self, port: Port, settled: bool = False) -> Port:
        c = self._ctx
        with c.lock:
            old = table_port(c.host.local())
            if int(port) == old:
                return Port(old)
            c.host.local_put(GwLocal(ssh_port=Port(int(port))))
            try:
                got = c.reassert("ssh_port")
            except (HostRefused, ApiError):
                if not settled:                    # sshd на названном порту — файл остаётся им
                    c.host.local_put(GwLocal(ssh_port=Port(old)))
                raise
            if got.state != "done":
                if not settled:
                    c.host.local_put(GwLocal(ssh_port=Port(old)))
                raise reassert_refusal(got)
            return Port(old)


__all__ = ["Entry", "checked"]
