"""sources.py — часть пакета nftguard (см. __init__): факты для сборки таблицы
модулем агента (порт `agent/firewall/spec/sources.Sources`).

Читает то же и так же, что прежний сборщик (`collect.build_spec`): имена пакета —
через пакет, источники `collect` — через модуль, поэтому подмены тестов доходят
и сюда. Что хранится в базе (устройства администратора, линки с VPN-транзитом,
прежние порты канала), отдаёт вызывающий — функциями: их зовут при каждой
сборке, без базы (команда терминала до старта бота) — пусто.
"""
from __future__ import annotations

from typing import Callable, Iterable, Mapping, Sequence

from awgbot.agent.firewall.spec.sources import Facts, Pair, Probe, Quarantined, Zone, ZoneTg
from awgbot.common import config, settings
from awgbot.infra import nftguard as pkg       # имена пакета — через него: их подменяют тесты
from awgbot.infra.nftguard import collect


def _none() -> tuple[()]:
    return ()


class Sources:
    """Факты сборки над прежним слоем. `admin`, `transit`, `channel_extra` — что
    из базы: адреса устройств администратора, линки слотов с VPN-транзитом,
    прежние порты канала после смены."""

    def __init__(self, admin: Callable[[], Iterable[str]] = _none,
                 transit: Callable[[], Iterable[str]] = _none,
                 channel_extra: Callable[[], Iterable[int]] = _none) -> None:
        self._admin = admin
        self._transit = transit
        self._extra = channel_extra

    def admin_addrs(self) -> Sequence[str]:
        return [str(a) for a in self._admin() or ()]

    def transit_links(self) -> Sequence[str]:
        return [str(t) for t in self._transit() or ()]

    def channel_extra(self) -> Sequence[int]:
        return [int(p) for p in self._extra() or ()]

    def held_hosts(self) -> Mapping[str, Sequence[str]]:
        return pkg.file_hosts()

    def facts(self) -> Facts:
        links = pkg.link_ifaces()
        q_ifs = pkg.quarantine_ifaces(links)
        rfp = collect.rfpeer()
        return Facts(
            ssh_port=int(settings.get_int("app.network.ssh_port", config.SSH_PORT)),
            allow=tuple(str(x) for x in settings.get("app.firewall.ssh_allow", []) or []),
            enabled=bool(pkg.enabled()),
            open_tcp=tuple(pkg._ports_from_conf(settings.get("app.firewall.open_tcp", []))),
            open_udp=tuple(pkg._ports_from_conf(settings.get("app.firewall.open_udp", []))),
            tunnel_nets4=tuple(pkg.tunnel_nets()),
            tunnel_ifs=tuple(pkg._tunnel_ifs()),
            awg_ports=tuple(pkg.listen_ports()),
            zone_link_ports=tuple(collect.zone_link_ports()),
            link_ifs=tuple(links),
            link_peers4=tuple(pkg.link_peer_addrs()),
            channel_port=int(pkg.link_channel_port()),
            wan_ifs=tuple(pkg.wan_ifaces()),
            admin_dns4=collect._admin_dns_addr(),
            lan_space4=collect._lan_space(),
            quarantine_ifs=tuple(q_ifs),
            quarantine=tuple(Quarantined(str(link), str(vps), str(gw))
                             for link, vps, gw in collect.quarantine_pairs(q_ifs)),
            pair=_pair(collect.pair_link()),
            rfp_offer4=str(rfp.get("rfp_offer4") or ""),
            rfp_self4=str(rfp.get("rfp_self4") or ""),
            zone=_zone(collect.guest_zone()),
            zone_tg=_zone_tg(collect.zone_tg()),
            probe=_probe(collect.quorum_probe()),
        )


def _pair(d: dict) -> Pair | None:
    return Pair(str(d["pair_if"]), str(d["pair_peer4"]), int(d["pair_port"])) if d else None


def _probe(d: dict) -> Probe | None:
    if not d:
        return None
    return Probe(str(d["probe_if"]), str(d["probe_net4"]), str(d["probe_resp4"]), int(d["probe_port"]))


def _zone_tg(d: dict) -> ZoneTg | None:
    if not d:
        return None
    return ZoneTg(str(d["zone_tg_if"]), str(d["zone_tg_net4"]), tuple(str(n) for n in d.get("tg_out4") or ()))


def _zone(d: dict) -> Zone | None:
    """Поля зоны так, как их собрал `collect.guest_zone`; зоны нет — `None`."""
    if not d:
        return None
    return Zone(
        phase=str(d.get("guest_phase") or ""),
        udp_port=int(d.get("guest_udp_port") or 0),
        udp_ports=tuple(int(p) for p in d.get("guest_udp_ports") or ()),
        veth_if=str(d.get("guest_veth_if") or ""),
        zone4=str(d.get("guest_zone4") or ""),
        zone_net4=str(d.get("guest_zone_net4") or ""),
        pool4=tuple(str(n) for n in d.get("guest_pool4") or ()),
        webhook_port=int(d.get("guest_webhook_port") or 0),
        tg_pool4=tuple(str(n) for n in d.get("tg_pool4") or ()),
        rf_if=str(d.get("guest_rf_if") or ""),
        rf_zone4=str(d.get("guest_rf_zone4") or ""),
        relay_to=str(d.get("relay_to") or ""),
        relay_udp_port=int(d.get("relay_udp_port") or 0),
        relay_udp_ports=tuple(int(p) for p in d.get("relay_udp_ports") or ()),
    )
