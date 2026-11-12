"""
agentports_slots_link.py — порты модулей слотов сервера агента (линк, пометка, смена
ключей, адреса в туннеле, VPN-транзит, бот шлюза) над прежним слоем.

Каждая операция зовёт прежний метод `services` или фасад службы хоста по имени в
момент вызова: тесты и сборки подменяют методы на экземпляре (`_run_link_script`,
`_link_privkey`, `_rekey_run`, `gw_bot_token`, `lan_off`, …), на классе
(`_link_units_stale`, `_SYS_NET`) и функции фасадов (`routing.*`, `awg.*`,
`settings.*`), и подмена доходит до модуля. Форма вызова прежнего метода — та же,
что была в прежнем теле. Отказ обвязки маршрута, который тело ловит, порт отдаёт
исключением модуля с теми же словами; отказ, который уходил вызывающему, — как есть.

Гостевой экземпляр модули собирает так же: его прежние методы отвечали по его же базе.
"""
from __future__ import annotations

import os

from awgbot.agent.slots.link.live import Live
from awgbot.agent.slots.link.ops import HostError, HostUnavailable, Ports, ScriptError
from awgbot.common import config


class _Rows:
    def __init__(self, services) -> None:
        self._s = services

    def gateways(self):
        return self._s.db.gateways()

    def gateway(self, slot):
        return self._s.db.gateway(slot)

    def gateway_by_device(self, device):
        return self._s.db.gateway_by_device(device)

    def gateway_add(self, device, link_if, port, cidr, *, slot_id):
        return self._s.db.gateway_add(device, link_if, port, cidr, slot_id=slot_id)

    def gateway_update(self, slot, **fields) -> None:
        self._s.db.gateway_update(slot, **fields)

    def gateway_set_preferred(self, slot) -> None:
        self._s.db.gateway_set_preferred(slot)

    def gateway_delete(self, slot) -> None:
        self._s.db.gateway_delete(slot)

    def get_device(self, device):
        return self._s.db.get_device(device)

    def get_device_by_pubkey(self, pub):
        return self._s.db.get_device_by_pubkey(pub)

    def list_devices(self, profile):
        return self._s.db.list_devices(profile)

    def admin_device_addresses(self, admin):
        return self._s.db.admin_device_addresses(admin)

    def device_names_by_address(self, addrs):
        return self._s.db.device_names_by_address(addrs)

    def archived_device_names_by_address(self, addrs):
        return self._s.db.archived_device_names_by_address(addrs)


def _host_error(fn):
    from awgbot.infra import routing
    try:
        return fn()
    except routing.RoutingUnavailable as e:
        raise HostUnavailable(str(e)) from None
    except routing.RoutingError as e:
        raise HostError(str(e)) from None


class _Host:
    def __init__(self, services) -> None:
        self._s = services

    def link_script(self, mode, env) -> None:
        from awgbot.infra import linkscripts
        try:
            linkscripts.slot(mode, env)
        except linkscripts.LinkScriptError as e:
            raise ScriptError(str(e)) from None

    def read_server_params(self):
        from awgbot.infra import awg
        return awg.read_server_params()

    def switch_lock(self):
        from awgbot.infra import routing
        return routing.switch_lock

    def mutation_lock(self):
        from awgbot.infra import routing
        return routing.mutation_lock

    def switch_active(self, link_if) -> None:
        from awgbot.infra import routing
        routing.switch_active(link_if)

    def peer_endpoint(self, link_if):
        from awgbot.infra import routing
        return _host_error(lambda: routing.link_peer_endpoint(link_if))

    def ping_peer(self, link_if):
        from awgbot.infra import routing
        return routing.ping_peer(link_if)

    def handshake_age(self, link_if):
        from awgbot.infra import routing
        return routing.link_handshake_age(link_if)

    def ensure_policy(self, *args) -> None:
        from awgbot.infra import routing
        routing.ensure_policy(*args)

    def drop_slot_policy(self, slot, link_if) -> None:
        from awgbot.infra import routing
        _host_error(lambda: routing.drop_slot_policy(slot, link_if))

    def invalidate_self_check(self) -> None:
        from awgbot.infra import routing
        _host_error(lambda: routing.invalidate_self_check())

    def ensure_slot_policy(self, slot, link_if, via) -> None:
        from awgbot.infra import routing
        _host_error(lambda: routing.ensure_slot_policy(slot, link_if, via=via))

    def ensure_mss_clamp(self, link_if) -> None:
        from awgbot.infra import routing
        _host_error(lambda: routing.ensure_mss_clamp(link_if))

    def lanmap_entry(self, slot, link_if, real, twin):
        from awgbot.infra import routing
        return routing.lanmap.Entry(slot, link_if, real, twin)

    def lanmap_render(self, entries, space, prefixes):
        from awgbot.infra import routing
        return routing.lanmap.render(entries, space, prefixes)

    def lanmap_put(self, entries, space, prefixes):
        from awgbot.infra import routing
        return _host_error(lambda: routing.lanmap.put(entries, space, prefixes))

    def lanmap_present(self):
        from awgbot.infra import routing
        return _host_error(lambda: routing.lanmap.present())

    def lanmap_table(self):
        from awgbot.infra import routing
        return routing.lanmap.TABLE

    def lanmap_log_prefix(self):
        from awgbot.infra import routing
        return routing.lanmap.LOG_PREFIX

    def slot_mark(self, slot):
        from awgbot.infra import routing
        return routing.slot_mark(slot)

    def dns_intercept_addr(self):
        from awgbot.infra import routing
        return routing.DNS_INTERCEPT_ADDR

    def admin_dns_addr(self):
        from awgbot.infra import admindns
        return admindns.addr()

    def resolver_private(self, addr):
        from awgbot.infra import resolver
        return resolver.is_private(addr)

    def resolver_installed(self):
        from awgbot.infra import resolver
        return resolver.installed()

    def nft_enabled(self):
        from awgbot.infra import nftguard
        return nftguard.enabled()

    def link_conf_exists(self, link_if):
        return os.path.exists(os.path.join(config.AWG_DIR, f"{link_if}.conf"))

    def link_up(self, link_if):
        # каталог интерфейсов — атрибут прежнего класса: тесты подменяют его там
        return os.path.isdir(os.path.join(self._s._SYS_NET, link_if))

    def link_conf_params(self, link_if):
        # живой конфиг линка читает прежний пакет линка
        from awgbot.domain.services.gateway_link import link
        return link.link_conf_params(link_if)

    def link_pubs(self, link_if):
        from awgbot.domain.backup import meta as _meta
        return _meta.link_pubs(link_if)

    def dns_for(self, iface):
        from awgbot.domain import configgen
        return configgen.dns_for(iface)

    def uplink_conf(self, conf):
        from awgbot.domain import configgen
        return configgen.gateway_uplink_conf(conf)

    def sign_verify(self, privkey, token):
        from awgbot.util import gwsign
        return gwsign.verify(privkey, token)

    def channel_key(self, privkey):
        from awgbot.util import gwlink
        return gwlink.channel_key(privkey)

    def jitter(self, base, frac):
        from awgbot.util import backoff
        return backoff.jitter(base, frac)


class _Lan:
    """Функции пространства адресов в туннеле — с прежним числом аргументов."""

    def max_slots(self):
        from awgbot.util import lanspace
        return lanspace.MAX_SLOTS

    def space(self):
        from awgbot.util import lanspace
        return lanspace.space()

    def too_wide(self, net):
        from awgbot.util import lanspace
        return lanspace.too_wide(net)

    def in_space(self, net, *space):
        from awgbot.util import lanspace
        return lanspace.in_space(net, *space)

    def twin_clash(self, slot, net, kept, *space):
        from awgbot.util import lanspace
        return lanspace.twin_clash(slot, net, kept, *space)

    def twin_net(self, slot, net, *space):
        from awgbot.util import lanspace
        return lanspace.twin_net(slot, net, *space)

    def twin_addr(self, slot, addr):
        from awgbot.util import lanspace
        return lanspace.twin_addr(slot, addr)

    def slot_prefix(self, slot, *space):
        from awgbot.util import lanspace
        return lanspace.slot_prefix(slot, *space)

    def space_problem(self, space, clients, links, admin_dns, intercept):
        from awgbot.util import lanspace
        return lanspace.space_problem(space, clients, links, admin_dns, intercept)


class _Setup:
    def admin_id(self):
        return config.ADMIN_ID

    def gw_interface(self):
        return config.ROUTING_GW_INTERFACE

    def gateways_max(self):
        return config.ROUTING_GATEWAYS_MAX

    def link_ports(self):
        return config.ROUTING_LINK_PORTS

    def link_cidrs(self):
        return config.ROUTING_LINK_CIDRS

    def routing_enabled(self):
        return config.ROUTING_ENABLED

    def fwmark(self):
        return config.ROUTING_FWMARK

    def client_subnets(self):
        return config.routing_client_subnets()

    def keepalive(self):
        from awgbot.common import settings
        return str(settings.get("app.client_config.keepalive_seconds", config.KEEPALIVE_SECONDS))

    def own_host(self):
        from awgbot.domain.services.selfhost import own_host
        return own_host()

    def server_token(self):
        return config.BOT_TOKEN

    def smb_tunnel(self):
        from awgbot.common import settings
        return settings.get_bool("app.routing.smb_tunnel", False)

    def smb_tunnel_off(self) -> None:
        from awgbot.common import settings
        settings.set_value("app.routing.smb_tunnel", False)

    def routing_off(self) -> None:
        from awgbot.common import settings
        settings.set_value("app.routing.enabled", False)


def live(services) -> Live:
    """Память процесса слотов экземпляра `services` — одна, сколько бы раз модуль ни собрался."""
    got: Live = services.__dict__.setdefault("_slots_live", Live())
    return got


def ports(services) -> Ports:
    from awgbot.domain.services.agentports_slots_link_nb import Hooks, Neighbors
    return Ports(rows=_Rows(services), host=_Host(services), lan=_Lan(), setup=_Setup(), nb=Neighbors(services),
                 h=Hooks(services), live=live(services))
