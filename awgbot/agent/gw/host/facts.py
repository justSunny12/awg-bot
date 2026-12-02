"""facts.py — факты последнего такта: запись после обхода и чтения без обращения к хосту.

До первого такта факты не известны: линк и аплинк — «не узнать» (`unknown`), юнит — `unknown`, автозапуск и
несекретные факты обхода (интерфейс локальной сети, подсети, штамп договора линка) — `None`; момент снятия —
«сейчас». Живость линка для `peers.alive` (итог, момент замера, «лежит с») — своим ключом рядом с фактами; ведётся
только по прочитанному: служба хоста молчала (`unknown`) — прежний итог остаётся, простой не начинается. Факты
меняются каждым тактом (момент снятия): их запись будит сторожа канала и тогда, когда счётчики линка стоят —
линк лёг или поднялся без трафика.
"""
from __future__ import annotations

import dataclasses
from typing import Final

from awgbot.agent.gw.host.model import Link, Plumbing, Probe, Uplink
from awgbot.agent.gw.host.month import Month
from awgbot.agent.gw.host.store import Alive, Seen, Store
from awgbot.agent.kernel.clock import Clock
from awgbot.proto.types import Bytes, Moment


class Facts:
    def __init__(self, *, store: Store, month: Month, clock: Clock) -> None:
        self._store: Final = store
        self._month: Final = month
        self._clock: Final = clock

    def blank(self) -> Seen:
        mon, rx, tx = self._month.current()
        link = Link(up=False, alive=False, handshake="unknown", age=None, rx=Bytes(0), tx=Bytes(0), addr=None,
                    peer=None, month=mon, month_rx=Bytes(rx), month_tx=Bytes(tx), at=self._clock.moment())
        up = Uplink(iface=None, handshake="unknown", age=None, endpoint="", endpoint_is_ip=False, device="",
                    rule=None, route=None)
        plumb = Plumbing(unit="unknown", enabled=None, mark="unknown", lan_addr=None, router=None,
                         installed=False)
        return Seen(link=link, uplink=up, plumbing=plumb)

    def seen(self) -> Seen:
        with self._store.snapshot():
            got = self._store.seen()
        return got if got is not None else self.blank()

    def observed(self, probe: Probe) -> Link:
        """Запомнить факты такта, досчитать месячный счёт линка по его счётчикам, живость и «лежит с». Пишет в
        транзакции вызывающего (такт монитора); вне её — своей."""
        link = probe.link
        with self._store.tx():
            was = self._store.alive()
            ok, at, down = was.ok, was.at, was.down_since
            if link.handshake != "unknown":
                # счётчики не прочитаны — не нули: замер пропускается, иначе следующий досчитал бы их дважды
                mon, rx, tx = self._month.count(int(link.rx), int(link.tx))
                link = dataclasses.replace(link, month=mon, month_rx=Bytes(rx), month_tx=Bytes(tx))
                ok, at = link.up, link.at
                down = None if link.up else (down or link.at)
            self._store.seen_put(Seen(link=link, uplink=probe.uplink, plumbing=probe.plumbing))
            self._store.alive_put(Alive(ok=ok, at=at, down_since=down))
        return link

    def alive_mark(self, ok: bool, at: Moment) -> None:
        """Замер живости вне такта: итог и момент; скачка и счёта простоя не ведёт."""
        with self._store.tx():
            self._store.alive_put(dataclasses.replace(self._store.alive(), ok=ok, at=at))

    def alive(self) -> Alive:
        """Живость линка по последнему замеру; не мерили — все поля `None`."""
        with self._store.snapshot():
            return self._store.alive()


__all__ = ["Facts"]
