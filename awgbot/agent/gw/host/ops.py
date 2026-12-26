"""ops.py — исполнитель договора gw.host: операции `Api` над частями модуля.

Тела — по частям: обход и самолечение (`probe`), замок применения и перевыставление (`lock`), транзакции
постановки (`txn`), перерезолв аплинка (`follow`), месячный счёт (`month`), метка выпуска (`issued`), факты такта
(`facts`). Методов вне `Api` у исполнителя нет.

Обход такта (`probe`) и запись его фактов (`observed`) монитор зовёт подряд в одном потоке; между ними и во время
обхода может пройти транзакция применения. Отметку замка применения на начало обхода помнит поток, а не модуль:
живой обход «🩺 Здоровье» из другого потока не сдвигает отметку обхода такта.
"""
from __future__ import annotations

import threading
from typing import Annotated, Final

from awgbot.agent.gw.host._host import Ifaces, Rig
from awgbot.agent.gw.host.facts import Facts
from awgbot.agent.gw.host.follow import Follower
from awgbot.agent.gw.host.issued import Issued
from awgbot.agent.gw.host.lock import Reasserter
from awgbot.agent.gw.host.model import (Applied, ConfSeen, Env, Followed, Healed, Link, LinkPeer, Plumbing, Probe,
                                        ReassertWhy, Table,
                                        Reasserted, Recovered, Stale, UnitState, Uplink, UplinkPut)
from awgbot.agent.gw.host.month import Month
from awgbot.agent.gw.host.probe import Prober, reads
from awgbot.agent.gw.host.txn import envmap
from awgbot.agent.gw.host.txn.envlink import EnvLink
from awgbot.agent.gw.host.txn.switch import Switch
from awgbot.agent.gw.host.txn.uplink import UplinkTxn
from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.wire.gwchan import wgconf
from awgbot.agent.wire.gwchan.doc import EnvPut, LinkConf, UplinkConf
from awgbot.proto.types import Bytes, Max, Min, Moment, Port


class GwHost:
    def __init__(self, *, rig: Rig, ifaces: Ifaces, clock: Clock, facts: Facts, prober: Prober, reasserter: Reasserter,
                 envlink: EnvLink, uplink: UplinkTxn, switch: Switch, follower: Follower, issued: Issued,
                 month: Month) -> None:
        self._rig: Final = rig
        self._ifaces: Final = ifaces
        self._clock: Final = clock
        self._facts: Final = facts
        self._prober: Final = prober
        self._rs: Final = reasserter
        self._envlink: Final = envlink
        self._uplink: Final = uplink
        self._switch: Final = switch
        self._follower: Final = follower
        self._issued: Final = issued
        self._month: Final = month
        self._walk: Final = threading.local()        # отметка замка применения на начало обхода этого потока

    # ── чтения последнего такта ─────────────────────────────────────────────
    def link(self) -> Link:
        return self._facts.seen().link

    def uplink(self) -> Uplink:
        return self._facts.seen().uplink

    def plumbing(self) -> Plumbing:
        return self._facts.seen().plumbing

    def conf_seen(self) -> ConfSeen:
        return self._facts.conf_seen()

    def issued(self) -> Moment | None:
        return self._issued.issued()

    def owed(self) -> bool:
        return self._rs.owed()

    def uplink_pending(self) -> bool:
        return self._uplink.pending()

    # ── чтения живьём ───────────────────────────────────────────────────────
    def probe(self) -> Probe:
        self._walk.mark = self._rs.lock.mark()
        return self._prober.probe()

    def unit(self) -> UnitState:
        return self._rs.unit_active()

    def table(self) -> Table:
        return self._prober.table()

    def env(self) -> Env:
        return envmap.model_env(self._rig.gw_env())

    def link_conf(self) -> LinkConf | None:
        conf = self._rig.gw_link_get("link")
        return None if conf is None else LinkConf(conf=wgconf.from_lines(conf))

    def uplink_conf(self) -> UplinkConf | None:
        conf = self._rig.gw_link_get("uplink")
        if conf is None:
            return None
        env = self._rig.gw_env()
        # PostUp/PostDown политики дописывает скрипт обвязки: в присланном сервером конфиге их нет
        return reads.uplink_of(conf, str(env.gateway_pubkey or ""), str(env.gateway_prev_pubkey or ""))

    def link_peer(self) -> LinkPeer | None:
        try:
            peers = self._ifaces.show(self._prober.link_if())
        except HostRefused as e:
            if e.refusal.code == "failed":
                return None                                # интерфейса линка в ядре нет
            raise                                          # не узнать — отказ общей формы, а не «интерфейса нет»
        # «жив» — тем же порогом, что `Link.alive` такта: рукопожатие было и не старше настройки модуля
        return reads.peer_of(peers, self._clock, self._prober.max_age(), self._clock.now().timestamp())

    # ── такт монитора ───────────────────────────────────────────────────────
    def observed(self, probe: Probe) -> Link:
        mark: int | None = getattr(self._walk, "mark", None)
        self._walk.mark = None
        return self._facts.observed(probe, calm=lambda: self._rs.lock.calm(mark))

    def heal(self, stale: Stale) -> Healed:
        return self._prober.heal(stale)

    # ── транзакции постановки ───────────────────────────────────────────────
    def reassert(self, why: ReassertWhy, throttled: bool = False) -> Reasserted:
        return self._rs.reassert(why, throttled)

    def apply(self, env: EnvPut, link: LinkConf | None) -> Applied:
        return self._envlink.apply(env, link)

    def uplink_put(self, up: UplinkConf, fresh: bool = False,
                   wait: Annotated[int, Min(0), Max(20)] = 20) -> UplinkPut:
        return self._uplink.put(up, fresh, wait)

    def uplink_keys_put(self, up: UplinkConf) -> UplinkPut:
        return self._uplink.keys_put(up)

    def uplink_recover(self) -> Recovered | None:
        return self._uplink.recover()

    def link_recover(self) -> bool:
        return self._envlink.recover()

    def link_switch(self, conf: LinkConf, joining: bool = False) -> Applied:
        return self._switch.link_switch(conf, joining)

    def uplink_follow(self) -> Followed:
        return self._follower.follow()

    def quarantine_put(self, conf: LinkConf, channel_port: Port | None) -> Applied:
        return self._switch.quarantine_put(conf, channel_port)

    def install(self, channel_port: Port | None, env: EnvPut) -> Applied:
        return self._switch.install(channel_port, env)

    def issued_raise(self, at: Moment) -> None:
        self._issued.raise_(at)

    def month_merge(self, month: Annotated[str, Max(7)], rx: Bytes, tx: Bytes) -> bool:
        merged = self._month.merge(str(month), int(rx), int(tx))
        if merged:
            self._facts.month_merged()
        return merged


__all__ = ["GwHost"]
