"""ops.py — исполнитель договора gw.host: операции `Api` над частями модуля.

Тела — по частям: обход и самолечение (`probe`), замок применения и перевыставление (`lock`), транзакции
постановки (`txn`), перерезолв аплинка (`follow`), месячный счёт (`month`), метка выпуска и токен пометки
(`issued`), факты такта (`facts`). Методов вне `Api` у исполнителя нет.
"""
from __future__ import annotations

from typing import Annotated, Final

from awgbot.agent.gw.host._host import Host
from awgbot.agent.gw.host.facts import Facts
from awgbot.agent.gw.host.follow import Follower
from awgbot.agent.gw.host.issued import Issued
from awgbot.agent.gw.host.lock import Reasserter
from awgbot.agent.gw.host.model import (NO_PEER, UPLINK_STALE_S, Applied, Env, Followed, Healed, Link, LinkPeer,
                                        Plumbing, Probe, ReassertWhy, Reasserted, Recovered, Stale, Uplink, UplinkPeer,
                                        UplinkPut)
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
from awgbot.common import srvaddr
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Addr4, Bytes, IfName, Max, Min, Moment, Port, Seconds, WgKey


class GwHost:
    def __init__(self, *, host: Host, clock: Clock, facts: Facts, prober: Prober, reasserter: Reasserter,
                 envlink: EnvLink, uplink: UplinkTxn, switch: Switch, follower: Follower, issued: Issued,
                 month: Month) -> None:
        self._host: Final = host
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

    # ── чтения последнего такта ─────────────────────────────────────────────
    def link(self) -> Link:
        return self._facts.seen().link

    def uplink(self) -> Uplink:
        return self._facts.seen().uplink

    def plumbing(self) -> Plumbing:
        return self._facts.seen().plumbing

    def issued(self) -> Moment | None:
        return self._issued.issued()

    # ── чтения живьём ───────────────────────────────────────────────────────
    def probe(self) -> Probe:
        return self._prober.probe()

    def env(self) -> Env:
        return envmap.model_env(self._host.gw_env())

    def link_conf(self) -> LinkConf | None:
        conf = self._host.gw_link_get("link")
        return None if conf is None else LinkConf(conf=wgconf.from_lines(conf))

    def uplink_conf(self) -> UplinkConf | None:
        conf = self._host.gw_link_get("uplink")
        if conf is None:
            return None
        env = self._host.gw_env()
        # PostUp/PostDown политики дописывает скрипт обвязки: в присланном сервером конфиге их нет
        text = wgconf.render(wgconf.drop_keys(wgconf.parse(wgconf.from_lines(conf)), ("PostUp", "PostDown")),
                             "uplink", conf.stamp)
        return UplinkConf(conf=text, pubkey=str(env.gateway_pubkey or ""), prev_pubkey=str(env.gateway_prev_pubkey or ""))

    def link_peer(self) -> LinkPeer | None:
        try:
            peers = self._host.show(self._prober.link_if())
        except HostRefused as e:
            if e.refusal.code == "failed":
                return None                                # интерфейса линка в ядре нет
            raise                                          # не узнать — отказ общей формы, а не «интерфейса нет»
        if len(peers) != 1:
            return None
        p = peers[0]
        host, port = srvaddr.split(p.endpoint)
        addr = srvaddr.unicast(host)
        ts = int(p.handshake or 0)
        # «жив» — тем же порогом, что `Link.alive` такта: рукопожатие было и не старше настройки модуля
        alive = bool(ts) and self._clock.now().timestamp() - ts <= self._prober.max_age()
        return LinkPeer(pub=WgKey(str(p.pub)), addr=Addr4(addr) if addr else None,
                        port=Port(port) if addr and port else None,
                        handshake=reads.moment_of(self._clock, ts) if ts else None, alive=alive)

    def uplink_peer(self) -> UplinkPeer | None:
        iface = self._prober.uplink_if_strict()            # не узнать — отказ: «аплинка нет» решило бы за аплинк
        if not iface:
            return None
        got = self._host.handshake(iface)                  # не ответила служба хоста — отказ общей формы
        if not got.present:
            return UplinkPeer(iface=IfName(iface), handshake="absent", age=None)
        if got.at is None:
            return UplinkPeer(iface=IfName(iface), handshake="never", age=None)
        age = Seconds(max(0, int(self._clock.now().timestamp()) - int(got.at)))
        # «свежее» — тем же порогом, что аплинк такта (`reads.uplink`)
        return UplinkPeer(iface=IfName(iface), handshake="fresh" if age <= UPLINK_STALE_S else "stale", age=age)

    def claim(self) -> Annotated[str, Max(1024)] | None:
        return self._issued.claim()

    # ── такт монитора ───────────────────────────────────────────────────────
    def observed(self, probe: Probe) -> Link:
        return self._facts.observed(probe)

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

    def link_switch(self, conf: LinkConf, joining: bool = False) -> Applied:
        return self._switch.link_switch(conf, joining)

    def link_peer_put(self, addr: Addr4, port: Port) -> bool:
        link_if = self._prober.link_if()
        peers = self._host.show(link_if)               # не ответила служба хоста — отказ общей формы
        if len(peers) != 1:
            raise ApiError("failed", {"why": NO_PEER})
        try:
            self._host.peer_endpoint_live(link_if, str(peers[0].pub), f"{addr}:{int(port)}")
        except HostRefused:
            return False
        return True

    def uplink_follow(self, name: Annotated[str, Max(253)] = "", expect: Addr4 | None = None) -> Followed:
        return self._follower.follow(name, expect)

    def quarantine_put(self, conf: LinkConf, channel_port: Port | None) -> Applied:
        return self._switch.quarantine_put(conf, channel_port)

    def install(self, channel_port: Port | None, env: EnvPut) -> Applied:
        return self._switch.install(channel_port, env)

    def issued_raise(self, at: Moment) -> None:
        self._issued.raise_(at)

    def month_merge(self, month: Annotated[str, Max(7)], rx: Bytes, tx: Bytes) -> bool:
        return self._month.merge(str(month), int(rx), int(tx))


__all__ = ["GwHost"]
