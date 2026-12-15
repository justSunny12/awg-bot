"""ops.py — исполнение договора модуля sshaccess на сервере: порт входа (sshd хоста).

Порт живёт в двух местах — в таблице файервола (настройка модуля `firewall`, её читает и пишет только
он: `filter().ssh_port`, `ssh_port_put`) и у самого sshd. Смена порта — долгая: здесь проверки входа, приём и
доведение — `change.py`. Отказ до смены — ничего не записано.
"""
from __future__ import annotations

import logging
from typing import Final, Sequence

from awgbot.agent.firewall import api as firewall_api
from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.sshaccess._host import Host
from awgbot.agent.sshaccess.change import Change
from awgbot.agent.sshaccess.model import FOREIGN_OWNER, PORT_TAKEN, SAME, Busy, OwnerKind, PortFact, SshdOwner
from awgbot.core.host.model import SshdOwner as HostOwner
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Port

log = logging.getLogger("awgbot.agent.sshaccess")


def owner_kind(kind: str) -> OwnerKind:
    """Владелец конфига словом договора: пусто у службы хоста — «никто»."""
    return "omv" if kind == "omv" else "generator" if kind == "generator" else "none"


def owner_of(got: HostOwner, effective: Sequence[int] | None) -> SshdOwner:
    return SshdOwner(kind=owner_kind(str(got.kind)), port=None if got.port is None else Port(int(got.port)),
                     files=[str(f) for f in got.files],
                     effective=None if effective is None else [Port(int(p)) for p in effective], detail=got.detail)


class SshAccess:
    def __init__(self, *, host: Host, firewall: firewall_api.Inbound, change: Change) -> None:
        self._host: Final = host
        self._fw: Final = firewall
        self._change: Final = change

    # ── чтение ───────────────────────────────────────────────────────────────
    def port(self) -> PortFact:
        table = Port(int(self._fw.filter().ssh_port))
        change = self._change.current()
        try:
            ports = sorted({int(p) for p in self._host.listening()})
        except HostRefused as e:
            # не узнать — не «не запущен» и не «расхождения нет»
            return PortFact(table=table, sshd="unknown", listening=[], why=e.refusal, drift=False, change=change)
        if not ports:
            return PortFact(table=table, sshd="stopped", listening=[], why=None, drift=False, change=change)
        # идущая смена — не расхождение: таблица впереди sshd по построению
        return PortFact(table=table, sshd="listening", listening=[Port(p) for p in ports], why=None,
                        drift=change is None and int(table) not in ports, change=change)

    def owner(self) -> SshdOwner:
        got = self._host.owner()                   # не узнать владельца — отказ, как прежде
        try:
            eff: Sequence[int] | None = self._host.effective()
        except HostRefused as e:
            log.info("sshd: порты по конфигу не прочитаны: %s", e)
            eff = None                             # «не узнать», а не «портов нет»
        return owner_of(got, eff)

    def port_busy(self, port: Port) -> Busy | None:
        got = self._host.port_busy(int(port))
        if got is None:
            return None
        return Busy(port=Port(int(port)), by=None if got.proc is None else str(got.proc))

    # ── смена порта ──────────────────────────────────────────────────────────
    def port_change(self, port: Port) -> PortFact:
        self._change.refuse_if_running()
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
        # порты sshd — всегда: не узнать — не менять (отказ службы хоста как есть)
        listening = {int(p) for p in self._host.listening()}
        if int(port) == int(old):
            raise ApiError("failed", {"why": SAME, "port": int(port)})
        if int(port) in listening:
            # sshd уже слушает этот порт, таблица — нет: смена кончается в вызове, задание не нужно
            self._fw.ssh_port_put(port, settled=True)
            return self.port()
        busy = self.port_busy(port)
        if busy is not None:
            raise ApiError("failed", {"why": PORT_TAKEN, "port": int(port), "by": busy.by})
        self._change.accept(old, port)
        return self.port()


__all__ = ["SshAccess", "owner_kind", "owner_of"]
