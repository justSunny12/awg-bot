"""port.py — исполнение общего договора `sshaccess.Api` на шлюзе: порт входа как факт sshd.

Порт на шлюзе — факт, а не настройка: конфигом sshd может владеть OMV, и порт задаёт он. Таблица обвязки держит
порт, записанный в `firewall.env` (`SSH_PORT`), и следует за sshd тактом монитора (`follow`). Смена порта —
только когда конфигом владеет агент: таблица (запись файла и перевыставление обвязки) → sshd → при отказе sshd
возврат таблицы. Порядок тот же, что на сервере: к перезапуску sshd новый порт уже открыт из туннеля и локальной
сети. Отказ до смены — ничего не записано.
"""
from __future__ import annotations

import logging
from typing import Final, Mapping

from awgbot.agent.gw.sshaccess.ctx import Ctx, held_port, owner_kind, reassert_refusal, table_port
from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.sshaccess.model import (FOREIGN_OWNER, PORT_TAKEN, SAME, SSHD, SSHD_DOWN, Busy, PortFact,
                                          PutHow, SshdOwner)
from awgbot.core.fw.model import GwLocal
from awgbot.core.model import Why
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Port, sys_text

log = logging.getLogger("awgbot.agent.gw.sshaccess")

# причина исполнителя задания `sshdport` → чем кончилась смена порта (без приставки `sshd_`)
_HOW: Final[Mapping[Why, PutHow]] = {
    "sshd_read": "read", "sshd_listen": "listen", "sshd_write": "write", "sshd_check": "check",
    "sshd_effective": "effective", "sshd_restart": "restart", "sshd_silent": "silent", "sshd_slow": "slow",
    "sshd_program": "program", "tool_missing": "program", "spawn": "program",
}


class PortOps:
    def __init__(self, ctx: Ctx) -> None:
        self._ctx: Final = ctx

    # ── чтения ───────────────────────────────────────────────────────────────
    def port(self) -> PortFact:
        local = self._ctx.host.local()
        table = Port(table_port(local))
        try:
            ports = sorted({int(p) for p in self._ctx.host.listening()})
        except HostRefused as e:
            # не узнать — не «не запущен» и не «расхождения нет»
            return PortFact(table=table, sshd="unknown", listening=[], why=e.refusal, drift=False)
        if not ports:
            return PortFact(table=table, sshd="stopped", listening=[], why=None, drift=False)
        return PortFact(table=table, sshd="listening", listening=[Port(p) for p in ports], why=None,
                        drift=int(table) not in ports)

    def owner(self) -> SshdOwner:
        got = self._ctx.host.owner()
        return SshdOwner(kind=owner_kind(str(got.kind)), port=None if got.port is None else Port(int(got.port)),
                         files=[str(f) for f in got.files])

    def port_busy(self, port: Port) -> Busy | None:
        got = self._ctx.host.port_busy(int(port))
        if got is None:
            return None
        return Busy(port=Port(int(port)), by=None if got.proc is None else str(got.proc))

    # ── смена порта ──────────────────────────────────────────────────────────
    def port_change(self, port: Port) -> PortFact:
        c = self._ctx
        with c.lock:
            local = c.host.local()
            try:
                listening = list(c.host.listening())
                down: HostRefused | None = None
            except HostRefused as e:
                listening, down = [], e
            old = held_port(listening, local) if listening else None
            owner = c.host.owner()                 # живьём: не узнать владельца — не менять
            c.owner_forget()
            kind = owner_kind(owner.kind)
            if kind != "none":
                # другая программа перепишет конфиг при первой своей генерации, и порт вернётся
                raise ApiError("failed", {"why": FOREIGN_OWNER, "kind": kind, "listening": old})
            if down is not None:
                raise down                         # слушающий порт не узнать — отказ службы хоста, не «не запущен»
            if old is None:
                raise ApiError("failed", {"why": SSHD_DOWN})
            if int(port) == old:
                raise ApiError("failed", {"why": SAME, "port": int(port)})
            busy = self.port_busy(port)
            if busy is not None:
                raise ApiError("failed", {"why": PORT_TAKEN, "port": int(port), "by": busy.by})
            was = local.ssh_port
            c.host.local_put(GwLocal(ssh_port=Port(int(port))))
            try:
                got = c.reassert("ssh_port")
            except (HostRefused, ApiError):
                self._file_back(old)
                raise
            if got.state != "done":
                self._file_back(old)
                raise reassert_refusal(got)
            try:
                ran, result = c.host.port_put(int(port))
            except HostRefused:
                self._back(old)
                raise
            if ran.end != "ok":
                self._back(old)
                how: PutHow = "slow" if ran.end == "timeout" else _HOW.get(ran.why or "unknown", "program")
                raise ApiError("failed", {"why": SSHD, "how": how,
                                          "path": None if result is None or result.path is None else result.path,
                                          "detail": sys_text(ran.text) if ran.text else ""})
            with c.store.tx():
                c.store.port_seen_put(int(port))   # сменили сами — такт об этом не скажет
            log.info("sshd шлюза: порт %s → %s", was if was is not None else old, int(port))
        try:
            return self.port()
        except HostRefused as e:
            # порт сменён и sshd на нём (задание кончилось удачей): отказ чтения после — не отказ смены
            log.warning("шлюз: порт после смены не перечитан: %s", e)
            return PortFact(table=Port(int(port)), sshd="listening", listening=[Port(int(port))], why=None, drift=False)

    def _file_back(self, old: int) -> None:
        try:
            self._ctx.host.local_put(GwLocal(ssh_port=Port(old)))
        except HostRefused as e:
            log.warning("шлюз: порт в firewall.env не возвращён на %s: %s", old, e)

    def _back(self, old: int) -> None:
        """sshd порт не принял — таблица к прежнему порту: файл и перевыставление; не встала — строка журнала,
        её доведёт такт монитора (порт как факт)."""
        self._file_back(old)
        try:
            got = self._ctx.reassert("ssh_port")
            if got.state != "done":
                log.warning("шлюз: таблица после отказа sshd не возвращена: %s %s", got.state, got.why)
        except (HostRefused, ApiError) as e:
            log.warning("шлюз: таблица после отказа sshd не возвращена: %s", e)


__all__ = ["PortOps"]
