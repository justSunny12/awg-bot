"""ops.py — исполнение договора модуля sshaccess на сервере: порт входа (sshd хоста).

Порт живёт в двух местах — в таблице файервола (настройка модуля `firewall`, её читает и пишет только
он: `filter().ssh_port`, `ssh_port_put`) и у самого sshd. Смена порта: сначала таблица открывает новый
порт, затем sshd; sshd не принял — таблица возвращается, иначе фильтр ждал бы порт, на котором sshd нет.
Срока отката нет намеренно: идущие сеансы перезапуск sshd не рвёт, а вернуть порт можно той же
операцией. Отказ до смены — ничего не записано.
"""
from __future__ import annotations

import logging
from typing import Final, Mapping

from awgbot.agent.firewall import api as firewall_api
from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.sshaccess._host import Host
from awgbot.agent.sshaccess.model import (BUSY, FOREIGN_OWNER, SAME, SSHD, Busy, OwnerKind, PortFact, PutHow,
                                          SshdOwner)
from awgbot.core.host.model import SshdOwner as HostOwner
from awgbot.core.model import Why
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Port, sys_text

log = logging.getLogger("awgbot.agent.sshaccess")

# причина исполнителя задания `sshdport` → чем кончилась смена порта (без приставки `sshd_`)
_HOW: Final[Mapping[Why, PutHow]] = {
    "sshd_read": "read", "sshd_listen": "listen", "sshd_write": "write", "sshd_check": "check",
    "sshd_effective": "effective", "sshd_restart": "restart", "sshd_silent": "silent", "sshd_slow": "slow",
    "sshd_program": "program", "tool_missing": "program", "spawn": "program",
}


def owner_kind(kind: str) -> OwnerKind:
    """Владелец конфига словом договора: пусто у службы хоста — «никто»."""
    return "omv" if kind == "omv" else "generator" if kind == "generator" else "none"


def owner_of(got: HostOwner) -> SshdOwner:
    return SshdOwner(kind=owner_kind(str(got.kind)), port=None if got.port is None else Port(int(got.port)),
                     files=[str(f) for f in got.files])


class SshAccess:
    def __init__(self, *, host: Host, firewall: firewall_api.Inbound) -> None:
        self._host: Final = host
        self._fw: Final = firewall

    # ── чтение ───────────────────────────────────────────────────────────────
    def port(self) -> PortFact:
        table = Port(int(self._fw.filter().ssh_port))
        try:
            ports = sorted({int(p) for p in self._host.listening()})
        except HostRefused as e:
            # не узнать — не «не запущен» и не «расхождения нет»
            return PortFact(table=table, sshd="unknown", listening=[], why=e.refusal, drift=False)
        if not ports:
            return PortFact(table=table, sshd="stopped", listening=[], why=None, drift=False)
        return PortFact(table=table, sshd="listening", listening=[Port(p) for p in ports], why=None,
                        drift=int(table) not in ports)

    def owner(self) -> SshdOwner:
        return owner_of(self._host.owner())

    def port_busy(self, port: Port) -> Busy | None:
        got = self._host.port_busy(int(port))
        if got is None:
            return None
        return Busy(port=Port(int(port)), by=None if got.proc is None else str(got.proc))

    # ── смена порта ──────────────────────────────────────────────────────────
    def port_change(self, port: Port) -> Port:
        old = Port(int(self._fw.filter().ssh_port))
        owner = self._host.owner()                 # не узнать владельца — не менять: «нет владельца» не факт
        kind = owner_kind(str(owner.kind))
        if kind != "none":
            # другая программа перепишет конфиг при первой своей генерации, и порт вернётся
            first: int | None = None
            try:
                ports = list(self._host.listening())
                first = int(ports[0]) if ports else None
            except HostRefused:
                pass
            raise ApiError("failed", {"why": FOREIGN_OWNER, "kind": kind, "listening": first})
        if int(port) == int(old):
            raise ApiError("failed", {"why": SAME, "port": int(port)})
        busy = self.port_busy(port)
        if busy is not None:
            raise ApiError("failed", {"why": BUSY, "port": int(port), "by": busy.by})
        self._fw.ssh_port_put(port)                # таблица открывает новый порт до перезапуска sshd
        try:
            ran, result = self._host.port_put(int(port))
        except HostRefused:
            # исход задания не известен (оборван провод, служба хоста перезапущена посреди): sshd мог уже перейти —
            # тогда возврат таблицы закрыл бы вход снаружи. Спросить, где он слушает; не узнать или не на новом —
            # таблица к прежнему порту (расхождение, если оно есть, назовёт такт)
            if self._moved(int(port)):
                log.warning("sshd: ответа о смене порта нет, но sshd слушает %s — таблица остаётся на нём", int(port))
                return old
            self._back(old)
            raise
        if ran.end == "ok":
            return old
        self._back(old)
        how: PutHow = "slow" if ran.end == "timeout" else _HOW.get(ran.why or "unknown", "program")
        raise ApiError("failed", {"why": SSHD, "how": how,
                                  "path": None if result is None or result.path is None else str(result.path),
                                  "detail": sys_text(ran.text) if ran.text else ""})

    def _moved(self, port: int) -> bool:
        try:
            return port in {int(p) for p in self._host.listening()}
        except HostRefused:
            return False

    def _back(self, old: Port) -> None:
        """sshd порт не принял — порт таблицы к прежнему. Настройка возвращается всегда (sshd на нём:
        `firewall.ssh_port_put`), таблица не встала — строка журнала, её доведёт сверка `firewall`."""
        try:
            self._fw.ssh_port_put(old)
        except (HostRefused, ApiError) as e:
            log.warning("sshd: порт таблицы не возвращён на %s: %s", int(old), e)


__all__ = ["SshAccess", "owner_kind", "owner_of"]
