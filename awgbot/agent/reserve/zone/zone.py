"""zone.py — гостевая зона на хосте резерва глазами агента: подсети на каждый вызов, план и нехватка, состояние,
размеры гостя, пакеты зоны, оболочка, разделы таблицы файервола; стороны линков и действия автоматов — свои части
(`links.py`, `acts.py`).

Правило «не узнать ≠ нет»: отказ службы хоста при чтении — `None` у чтения (план, состояние, живость, счётчики), а у
разделов файервола — `FactsUnknown`; ни нулём, ни «зоны нет» он не становится.
"""
from __future__ import annotations

import ipaddress
import logging
import threading
from typing import Callable, Final, Sequence

from awgbot.agent.firewall.api import FactsUnknown
from awgbot.agent.firewall.model import Zone as FwZone
from awgbot.agent.firewall.model import ZonePhase, ZoneTg
from awgbot.agent.kernel.conf import Conf
from awgbot.agent.kernel.events import Emitter
from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.reserve.fsm.table import Event
from awgbot.agent.reserve.model import RSV_CIDRS, ZONE_CIDR, ZONE_POOL, ZONE_RF_CIDR, ZONE_TG_CIDR
from awgbot.agent.reserve.zone.acts import Acts
from awgbot.agent.reserve.zone.api import ZoneHost
from awgbot.agent.reserve.zone.links import Keypair, Links, RandBelow
from awgbot.agent.reserve.zone.model import TOOLS, CloneCount, Shortage, ZoneAct, ZoneRefused
from awgbot.agent.reserve.zone.needs import (Configs, FwSync, Listening, Memory, PeerSt, Released, Resolver,
                                             Telegram)
from awgbot.agent.reserve.zone.record import Store
from awgbot.agent.routing.model import TABLE
from awgbot.agent.slots.model import CHANNEL_PORT
from awgbot.agent.wire.pair.words import ZoneAsk, ZoneSide
from awgbot.common import probenet
from awgbot.common.nets import noverlap
from awgbot.core.zone.model import (MEM_MB_MAX, Plan, Tool, ZoneLive, ZoneNets, ZoneState, guest_memory_mb,
                                    guest_need_mb, store_mb)
from awgbot.proto import events as ev
from awgbot.proto.types import Addr4, Bytes, IfName, Net4, Port, sys_text

log = logging.getLogger("awgbot.agent.reserve")

# стороны veth у хоста — имена скрипта зоны: гость, РФ-трафик, выход шлюзов основы в Telegram
VETH_GUEST: Final = IfName("awggv-h")
VETH_RF: Final = IfName("awggr-h")
VETH_TG: Final = IfName("awggx-h")
_PHASES: Final[tuple[ZonePhase, ...]] = ("taking", "serving", "relay")
_MB: Final = 1 << 20


def _net(raw: object, fallback: str) -> Net4:
    try:
        return Net4(str(ipaddress.ip_network(str(raw or fallback), strict=False)))
    except ValueError:
        return Net4(str(ipaddress.ip_network(fallback, strict=False)))


def _second(net: str | None) -> Addr4 | None:
    """Второй адрес /30 — сторона зоны (первый — хоста)."""
    try:
        hosts = list(ipaddress.ip_network(str(net or ""), strict=False).hosts())
    except ValueError:
        return None
    return Addr4(str(hosts[1])) if len(hosts) >= 2 else None


def _relay(to: str | None) -> tuple[Addr4 | None, Port | None]:
    host, _, port = str(to or "").rpartition(":")
    try:
        addr = ipaddress.IPv4Address(host)
    except ValueError:
        return None, None
    return (Addr4(str(addr)), Port(int(port))) if port.isdigit() and 0 < int(port) < 65536 else (None, None)


class ZoneBody:
    """Исполнение `api.Zone` на хосте резерва."""

    def __init__(self, host: ZoneHost, settings: Conf, resolver: Resolver, telegram: Telegram, configs: Configs,
                 peers_st: PeerSt, *, store: Store, events: Emitter, listening: Listening, released: Released,
                 memory: Memory | None, fw_sync: FwSync | None, keypair: Keypair, rand: RandBelow) -> None:
        self._host: Final = host
        self._settings: Final = settings
        self._resolver: Final = resolver
        self._telegram: Final = telegram
        self._events: Final = events
        self._memory: Final = memory
        self._fw_sync: Final = fw_sync
        self._pool_told: set[str] = set()
        self._tools_lock: Final = threading.Lock()
        self._links: Final = Links(store, host, configs, peers_st, listening, cidrs=self._cidrs,
                                   channel_port=self._channel_port, shell=self._shell, keypair=keypair, rand=rand)
        self._acts: Final = Acts(self, host, store, telegram, released=released, channel_port=self._channel_port,
                                 links_drop=self._links.drop)

    # ── настройки ────────────────────────────────────────────────────────────
    def _channel_port(self) -> int:
        return int(self._settings.get(CHANNEL_PORT))

    def _cidrs(self) -> Sequence[object]:
        raw = self._settings.get(RSV_CIDRS)
        return tuple(raw) if isinstance(raw, (list, tuple)) else ()

    def _pool(self) -> Net4:
        """Пул NETMAP: сеть IPv4 — как есть; иное скрипту не уходит — умолчание и строка журнала один раз на значение
        (иначе план молча остался бы пустым, а причина «NETMAP не встал» — ложной)."""
        raw = str(self._settings.get(ZONE_POOL) or ZONE_POOL.default).strip()
        try:
            net = ipaddress.ip_network(raw, strict=False)
            if net.version != 4:
                raise ValueError("не IPv4")
            return Net4(str(net))
        except ValueError as e:
            if raw not in self._pool_told:
                self._pool_told.add(raw)
                log.warning("резерв: reserve.zone_pool = %r не разобран (%s) — NETMAP подсетей клонов по умолчанию %s",
                            raw, e, ZONE_POOL.default)
            return Net4(ZONE_POOL.default)

    def nets(self) -> ZoneNets:
        return ZoneNets(_net(self._settings.get(ZONE_CIDR), ZONE_CIDR.default),
                        _net(self._settings.get(ZONE_RF_CIDR), ZONE_RF_CIDR.default),
                        _net(self._settings.get(ZONE_TG_CIDR), ZONE_TG_CIDR.default),
                        self._pool(), int(self._settings.get(TABLE)))

    # ── чтения ───────────────────────────────────────────────────────────────
    def plan(self) -> Plan | None:
        try:
            return self._host.plan(self.nets())
        except HostRefused as e:
            log.info("резерв: план зоны не прочитан: %s", e)
            return None

    def lack(self, db_bytes: Bytes) -> Shortage | None:
        plan = self.plan()
        if plan is None:
            return Shortage("plan")
        if not plan.dnsmasq:
            return Shortage("dnsmasq")
        if not plan.python:
            return Shortage("python")
        if plan.webhook_port is None:
            return Shortage("webhook_port")
        free = self._memory() if self._memory is not None else None
        if free is None:
            return None                                  # память не узнать — памятью не отказывает
        need, have = guest_need_mb(int(db_bytes)), int(free) // _MB
        return Shortage("memory", need, have) if have < need else None

    def state(self) -> ZoneState | None:
        try:
            return self._host.state()
        except HostRefused as e:
            log.info("резерв: состояние зоны не прочитано: %s", e)
            return None

    def live(self) -> ZoneLive | None:
        try:
            return self._host.live(self.nets())
        except HostRefused as e:
            log.info("резерв: зона со слов ядра не прочитана: %s", e)
            return None

    def guest_db(self, extra: int = 0) -> Bytes:
        try:
            sizes = self._host.guest_sizes()
        except HostRefused:
            return Bytes(max(0, int(extra)))
        return Bytes(max(int(sizes.db), int(sizes.rep_db), max(0, int(extra))))

    def fit(self, db_bytes: int = 0) -> int:
        # за обслуживание база растёт, а реплика при передаче бота и снимок её несут: потолок — по ним, а не по пакету
        db = int(self.guest_db(db_bytes))
        mb = min(MEM_MB_MAX, guest_memory_mb(db))
        nets = self.nets()
        try:
            self._host.store_mount(nets, store_mb(db))
            self._host.guest_mem(nets, mb)
        except (ZoneRefused, HostRefused) as e:
            log.warning("резерв: потолок памяти гостя по базе %d МБ не записан: %s", -(-db // _MB), e)
            return 0
        log.info("резерв: потолок памяти гостя %d МБ (база %d МБ)", mb, -(-db // _MB))
        return mb

    # ── стороны линков ───────────────────────────────────────────────────────
    def links_put(self, asks: Sequence[ZoneAsk]) -> tuple[ZoneSide, ...]:
        return self._links.put(asks)

    def sides(self) -> tuple[ZoneSide, ...]:
        return self._links.sides()

    def link_rx(self, slot: int) -> int | None:
        return self._links.rx(slot)

    def clone_count(self) -> CloneCount | None:
        st = self.state()
        if st is None:
            return None
        ifaces = st.ifaces or ((st.iface,) if st.iface else ())
        if not ifaces:
            return None
        rx = tx = 0
        for name in ifaces:                              # все клоны (окно переезда профилей — два)
            try:
                peers = self._host.iface_show(name)
            except HostRefused as e:
                log.info("резерв: счётчики клона %s не прочитаны: %s", name, e)
                return None
            for p in peers:
                if p.allowed and probenet.is_probe(str(p.allowed[0])):
                    continue                             # пиры-зонды кворума — не трафик пользователей
                rx += int(p.rx)
                tx += int(p.tx)
        return CloneCount(Bytes(rx), Bytes(tx))

    # ── пакеты и оболочка ────────────────────────────────────────────────────
    def tools_missing(self) -> tuple[Tool, ...]:
        plan = self.plan()
        if plan is None:
            return ()
        have = {"dnsmasq": plan.dnsmasq, "conntrack": plan.conntrack}
        return tuple(t for t in TOOLS if not have[t])

    def tools_install(self, names: tuple[Tool, ...]) -> None:
        want = tuple(n for n in names if n in TOOLS)
        if not want or not self._tools_lock.acquire(blocking=False):
            return                                       # уже ставятся — второй установки не нужно
        threading.Thread(target=self._tools_run, args=(want,), name="rsv-zone-tools", daemon=True).start()

    def _tools_run(self, names: tuple[Tool, ...]) -> None:
        try:
            try:
                self._host.install_tools(names)
                log.warning("резерв: для гостевой зоны поставлены пакеты: %s", " ".join(names))
                return
            except ZoneRefused as e:
                reason, detail = e.why or e.end, e.detail
            except HostRefused as e:
                reason, detail = e.refusal.why or e.refusal.code, e.refusal.detail
            log.warning("резерв: пакеты зоны не поставлены (%s): %s %s", " ".join(names), reason, detail)
            fields: dict[str, object] = {"reason": reason}
            if detail:
                fields["os"] = sys_text(detail)
            self._events.emit(ev.evt_reservePair_zone_tools_failed, "", fields)
        except Exception as e:                           # noqa: BLE001 — фоновая установка не роняет процесс
            log.warning("резерв: установка пакетов зоны сорвалась: %s", e)
        finally:
            self._tools_lock.release()

    def _shell(self) -> tuple[str, ...]:
        return self._host.shell(self.nets(), Port(self._channel_port()))

    def shell_ensure(self) -> bool:
        if not self._links.present():
            return False
        live = self.live()
        if live is None:
            return False                                 # не узнать — ничего не поднимаю
        if live.zone:
            return True
        try:
            self._shell()
        except (ZoneRefused, HostRefused) as e:
            log.warning("резерв: оболочка зоны не поднялась: %s", e)
            return False
        if self._fw_sync is not None:
            try:
                self._fw_sync()
            except Exception as e:                       # noqa: BLE001 — таблица пересоберётся своим тактом
                log.warning("резерв: файервол после подъёма зоны не перерисован: %s", e)
        log.info("резерв: оболочка зоны поднята заново (стороны линков: %s)",
                 ", ".join(str(s) for s in self._links.present()))
        return True

    # ── разделы таблицы файервола ────────────────────────────────────────────
    def _facts(self) -> ZoneState:
        try:
            return self._host.state()
        except HostRefused:
            raise FactsUnknown() from None

    def fw_zone(self) -> FwZone | None:
        st = self._facts()
        phase = next((p for p in _PHASES if p == st.phase), None)
        if phase is None:
            return None
        nets = self.nets()
        guest = phase in ("taking", "serving")
        zone_net = _net(st.zone_cidr, nets.zone_cidr) if guest else None
        rf_zone4 = _second(st.zone_rf_cidr or nets.rf_cidr) if guest else None
        relay4, relay_port = _relay(st.relay_to) if phase == "relay" and st.ports else (None, None)
        tg_pool: tuple[Net4, ...] = ()
        if phase == "serving":
            tg = self._telegram.networks()
            tg_pool = tuple(Net4(n) for n in noverlap([str(x) for x in (*tg.core, *tg.learned)]))
        return FwZone(phase=phase, udp_ports=tuple(st.ports),
                      veth_if=VETH_GUEST if guest else None,
                      zone4=_second(zone_net) if zone_net else None, zone_net4=zone_net,
                      pool4=tuple(m.block for m in st.netmap) if guest else (),
                      webhook_port=st.webhook_port if phase == "serving" else None, tg_pool4=tg_pool,
                      rf_if=VETH_RF if rf_zone4 else None, rf_zone4=rf_zone4,
                      relay_host4=relay4, relay_port=relay_port)

    def fw_tg(self) -> ZoneTg | None:
        st = self._facts()
        if not st.tg:
            return None
        out = tuple(self._telegram.networks().out)
        if not out:
            return None
        return ZoneTg(VETH_TG, _net(st.zone_tg_cidr, self.nets().tg_cidr), out)

    def link_ports(self) -> tuple[Port, ...]:
        return self._links.ports()

    # ── действия автоматов ───────────────────────────────────────────────────
    def execute(self, op: ZoneAct, key: str) -> Event:
        return self._acts.execute(op, key)


__all__ = ["VETH_GUEST", "VETH_RF", "VETH_TG", "ZoneBody"]
