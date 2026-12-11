"""facts.py — что сборке таблицы нужно знать о хосте и соседях, одним снимком.

Факты — как есть, решений здесь нет: интерфейсы и подсети пользователей (`peers`), порты всех
конфигов каталога AWG (`peers.heads`: интерфейсы сервера, линки слотов), линки слотов и
заявок сопряжения (`slots.fw_links` целиком: линк слота чужой линии остаётся в таблице, как любой),
порт канала, пространство адресов в туннеле, резолвер администратора, адреса устройств
администратора, внешние интерфейсы хоста (`route.default_devs`).

Не узнать то, без чего таблица заменила бы принятую неполной, — отказ, а не сборка: `HostRefused`
службы хоста (конфиг каталога не прочитан, служба хоста молчит о маршрутах). Резолвер администратора не узнан — адрес из принятой таблицы (по незнанию правило не
снимается и не ставится на догадку).
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from typing import Final

from awgbot.agent.devices import api as devices_api
from awgbot.agent.firewall._host import Host
from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.peers import api as peers_api
from awgbot.agent.peers.model import Iface
from awgbot.agent.resolver import api as resolver_api
from awgbot.agent.slots import api as slots_api
from awgbot.core.fw.model import HostSpec

log = logging.getLogger("awgbot.agent.firewall")

_IFNAME: Final = re.compile(r"[A-Za-z0-9_.-]{1,15}")


@dataclass(frozen=True)
class Quarantined:
    link: str
    vps4: str
    gw4: str


@dataclass(frozen=True)
class Facts:
    tunnel_nets4: tuple[str, ...]                        # подсети пользователей
    tunnel_ifs: tuple[str, ...]                          # интерфейсы AWG сервера
    awg_ports: tuple[int, ...]                           # порты интерфейсов AWG и линков
    link_ifs: tuple[str, ...]                            # линки слотов и заявок
    link_peers4: tuple[str, ...]                         # адреса шлюзов в линках
    transit_links: tuple[str, ...]                       # линки с VPN-транзитом
    quarantine: tuple[Quarantined, ...]                  # линки сопряжения и их пары адресов
    quarantine_ifs: tuple[str, ...]
    channel_port: int                                    # порт канала; 0 — линков нет
    channel_extra: tuple[int, ...]                       # прежние порты канала, ещё открытые
    wan_ifs: tuple[str, ...]
    admin4: tuple[str, ...]                              # адреса устройств администратора
    admin_dns4: str | None
    lan_space4: str | None


class Gather:
    def __init__(self, *, host: Host, devices: devices_api.Api, peers: peers_api.Ifaces,
                 resolver: resolver_api.Api, slots: slots_api.Api) -> None:
        self._host: Final = host
        self._devices: Final = devices
        self._peers: Final = peers
        self._resolver: Final = resolver
        self._slots: Final = slots

    def tunnel_nets(self) -> tuple[str, ...]:
        """Подсети пользователей: основная и окна переезда."""
        return tuple(dict.fromkeys(str(i.subnet) for i in self._served()))

    def _served(self) -> list[Iface]:
        # прежний основной с финала переезда — не интерфейс сервера, а хвост к уборке: ни его подсети, ни имени
        # таблице не нужно (устройства на нём перестают пересылаться с первой пересборки после финала — её будит
        # коммит финала у `peers`). Порт его конфига приходит перечнем конфигов (`heads`), пока конфиг лежит
        return [i for i in self._peers.ifaces() if i.role != "old"]

    def facts(self, accepted: HostSpec | None) -> Facts:
        ifaces = self._served()
        ports: list[int] = []
        for i in ifaces:
            for p in (i.port, i.declared):
                if p is not None and int(p) not in ports:
                    ports.append(int(p))
        for head in self._peers.heads():                  # отказ — таблица не собирается
            if head.port is not None and int(head.port) not in ports:
                ports.append(int(head.port))
        nets = tuple(dict.fromkeys(str(i.subnet) for i in ifaces))
        tunnel_ifs = tuple(dict.fromkeys(str(i.name) for i in ifaces))
        links = self._slots.fw_links()
        link_ifs = tuple(dict.fromkeys(str(f.link) for f in links))
        peers4 = tuple(dict.fromkeys(str(f.gw4) for f in links if f.gw4 is not None))
        for f in links:
            if f.port is not None and int(f.port) not in ports:
                ports.append(int(f.port))
        quarantine = tuple(Quarantined(str(f.link), str(f.vps4), str(f.gw4)) for f in links
                           if f.quarantined and f.vps4 is not None and f.gw4 is not None)
        q_ifs = tuple(dict.fromkeys(str(f.link) for f in links if f.quarantined))
        transit = tuple(dict.fromkeys(str(f.link) for f in links if f.transit))
        chan = self._slots.channel_ports()
        channel = int(chan.port or 0) if link_ifs else 0
        extra_ports = tuple(int(p) for p in chan.extra if int(p) and int(p) != channel) if link_ifs else ()
        skip = set(tunnel_ifs) | set(link_ifs)
        wan = tuple(d for d in dict.fromkeys(self._wan()) if d not in skip and _IFNAME.fullmatch(d))
        admin = self._resolver.admin_state()                # без пробы: сборке ответ резолвера не нужен
        if admin.installed is None:
            dns4 = None if accepted is None or accepted.admin_dns4 is None else str(accepted.admin_dns4)
        else:
            dns4 = str(admin.addr) if admin.installed else None
        lan = self._slots.lan_space()
        return Facts(tunnel_nets4=nets, tunnel_ifs=tunnel_ifs, awg_ports=tuple(ports), link_ifs=link_ifs,
                     link_peers4=peers4, transit_links=transit, quarantine=quarantine, quarantine_ifs=q_ifs,
                     channel_port=channel, channel_extra=extra_ports, wan_ifs=wan,
                     admin4=tuple(str(a) for a in self._devices.admin_addresses()), admin_dns4=dns4,
                     lan_space4=None if lan is None else str(lan))

    def _wan(self) -> list[str]:
        """Внешние интерфейсы хоста. Маршрутов нет или программа их не прочитала — пусто (правила «частное
        — не в WAN» нет, как и при своём запуске `ip`); служба хоста не ответила вовсе — отказ сборки:
        таблица, молча собранная без внешних интерфейсов, заменила бы принятую."""
        try:
            return list(self._host.default_devs())
        except HostRefused as e:
            r = e.refusal
            if r.code == "failed" or (r.code == "unavailable" and r.why == "program"):
                log.warning("файервол: маршруты по умолчанию не прочитаны (%s %s) — внешних интерфейсов нет",
                            r.code, r.why)
                return []
            raise


__all__ = ["Facts", "Gather", "Quarantined"]
