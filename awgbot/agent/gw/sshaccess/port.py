"""port.py — исполнение общего договора `sshaccess.Api` на шлюзе: порт входа как факт sshd.

Порт на шлюзе — факт, а не настройка: конфигом sshd может владеть OMV, и порт задаёт он. Таблица обвязки держит
порт, записанный в `firewall.env` (`SSH_PORT`), и следует за sshd тактом монитора (`follow`). Смена порта —
только когда конфигом владеет агент, и долгая: здесь проверки входа, приём и доведение — `change.py`. Порядок тот
же, что на сервере: таблица (запись файла и перевыставление обвязки) → sshd → при отказе sshd возврат таблицы; к
перезапуску sshd новый порт уже открыт из туннеля и локальной сети. Отказ до смены — ничего не записано.
"""
from __future__ import annotations

import logging
from typing import Final

from awgbot.agent.gw.sshaccess.change import Change
from awgbot.agent.gw.sshaccess.ctx import Ctx, held_port, owner_kind, table_port
from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.sshaccess.model import FOREIGN_OWNER, PORT_TAKEN, SAME, SSHD_DOWN, Busy, PortFact, SshdOwner
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Port

log = logging.getLogger("awgbot.agent.gw.sshaccess")


class PortOps:
    def __init__(self, ctx: Ctx, change: Change) -> None:
        self._ctx: Final = ctx
        self._change: Final = change

    # ── чтения ───────────────────────────────────────────────────────────────
    def port(self) -> PortFact:
        return self._fact(Port(table_port(self._ctx.host.local())))

    def _fact(self, table: Port) -> PortFact:
        change = self._change.current()
        try:
            ports = sorted({int(p) for p in self._ctx.host.listening()})
        except HostRefused as e:
            # не узнать — не «не запущен» и не «расхождения нет»
            return PortFact(table=table, sshd="unknown", listening=[], why=e.refusal, drift=False, change=change)
        if not ports:
            return PortFact(table=table, sshd="stopped", listening=[], why=None, drift=False, change=change)
        # идущая смена — не расхождение: таблица впереди sshd по построению
        return PortFact(table=table, sshd="listening", listening=[Port(p) for p in ports], why=None,
                        drift=change is None and int(table) not in ports, change=change)

    def owner(self) -> SshdOwner:
        got = self._ctx.host.owner()                 # не узнать владельца — отказ, как прежде
        # порты по конфигу — только чтение `sshd -T`: конфиг sshd шлюза (и OMV, если он владеет им) не трогается
        try:
            eff: list[Port] | None = [Port(int(p)) for p in self._ctx.host.effective()]
        except HostRefused as e:
            log.info("шлюз: порты sshd по конфигу не прочитаны: %s", e)
            eff = None                               # «не узнать», а не «портов нет»
        return SshdOwner(kind=owner_kind(str(got.kind)), port=None if got.port is None else Port(int(got.port)),
                         files=[str(f) for f in got.files], effective=eff, detail=got.detail)

    def port_busy(self, port: Port) -> Busy | None:
        got = self._ctx.host.port_busy(int(port))
        if got is None:
            return None
        return Busy(port=Port(int(port)), by=None if got.proc is None else str(got.proc))

    # ── смена порта ──────────────────────────────────────────────────────────
    def port_change(self, port: Port) -> PortFact:
        c = self._ctx
        with c.lock:
            self._change.refuse_if_running()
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
            self._change.accept(old, int(port))
        try:
            return self.port()
        except HostRefused as e:
            # смена принята (запись стоит, исход доведёт такт): отказ чтения файла после — не отказ приёма
            log.warning("шлюз: порт после приёма смены не перечитан: %s", e)
            return self._fact(Port(int(port)))


__all__ = ["PortOps"]
