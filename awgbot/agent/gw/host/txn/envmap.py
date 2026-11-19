"""envmap.py — строки юнита обвязки: раздел `env` документа ↔ параметры обвязки службы хоста.

Документ называет строки юнита ключами `EnvKey` и значениями-строками (списки — через пробел, `LAN_MODE` —
«1»/«0»); служба хоста держит их типами `core.link.model.GwEnv`. Сравнение «что изменилось» — по строке юнита
в одном виде (пробелы и запятые между элементами схлопнуты): пустое значение документа — «строки нет».

Окружение проверки конфига линка у шлюза в сопряжении (`join_env`): юнита обвязки ещё нет, и подсеть
пользователей и подсети соседей скрипт взял бы по умолчанию. Значения — из `AllowedIPs` самого конфига (его
собрал сервер: подсеть пользователей первой, затем /30 линка и префиксы соседей); резолвера в `AllowedIPs` нет —
его довезёт документ. Конфиг по токену (только /30 линка) — окружения нет: вид проверки «сопряжение» служба
хоста узнаёт по самому конфигу.
"""
from __future__ import annotations

import ipaddress
from typing import Final, Mapping

from awgbot.agent.gw.host.model import Env
from awgbot.agent.wire.gwchan import wgconf
from awgbot.agent.wire.gwchan.doc import ENV_KEYS, EnvKey, EnvPut
from awgbot.core.link.model import GwEnv, GwEnvKey
from awgbot.proto.types import Addr4, Net4, Port

FIELD: Final[Mapping[EnvKey, GwEnvKey]] = {
    "CLIENT_SUBNET": "client_subnet", "ADMIN_IPS": "admin_ips", "LAN_MODE": "lan_mode", "LAN_SUBNETS": "lan_subnets",
    "RESOLVER": "resolver", "PEER_LAN_NETS": "peer_lan_nets", "LINK_CHANNEL_PORT": "link_channel_port"}


def norm(value: object) -> str:
    """Значение строки юнита в одном виде: элементы через один пробел."""
    return " ".join(str(value if value is not None else "").replace(",", " ").split())


def text_of(env: GwEnv, name: str) -> str:
    """Поле параметров обвязки — строкой юнита; не задано — пусто."""
    value = getattr(env, name)
    if value is None:
        return ""
    if isinstance(value, bool):
        return "1" if value else "0"
    if isinstance(value, tuple):
        return " ".join(str(v) for v in value)
    return str(value)


def changes(put: EnvPut, now: GwEnv) -> tuple[EnvKey, ...]:
    """Ключи документа, чьи строки расходятся с юнитом, — в порядке документа."""
    return tuple(k for k in ENV_KEYS if k in put and norm(put[k]) != norm(text_of(now, FIELD[k])))


def _addr(raw: str) -> Addr4:
    return Addr4(str(ipaddress.IPv4Address(raw)))


def _net(raw: str) -> Net4:
    return Net4(str(ipaddress.IPv4Network(raw, strict=False)))


def _port(raw: str) -> Port:
    port = int(raw)
    if not 0 < port < 65536:
        raise ValueError("link_channel_port")
    return Port(port)


def patch_of(put: EnvPut, keys: tuple[EnvKey, ...]) -> tuple[GwEnv, tuple[GwEnvKey, ...]]:
    """Правка юнита по названным ключам: непустые — записать, пустые — снять. Не по форме — `ValueError`."""
    want = {FIELD[k]: norm(put.get(k, "")) for k in keys}
    drop = tuple(f for f, v in want.items() if not v)

    def get(name: GwEnvKey) -> str:
        return want.get(name, "")
    subnet, admins, lan, subnets = get("client_subnet"), get("admin_ips"), get("lan_mode"), get("lan_subnets")
    resolver, peers, port = get("resolver"), get("peer_lan_nets"), get("link_channel_port")
    patch = GwEnv(client_subnet=_net(subnet) if subnet else None,
                  admin_ips=tuple(_addr(i) for i in admins.split()) if admins else None,
                  lan_mode=(lan == "1") if lan else None,
                  lan_subnets=tuple(_net(i) for i in subnets.split()) if subnets else None,
                  resolver=_addr(resolver) if resolver else None,
                  peer_lan_nets=tuple(_net(i) for i in peers.split()) if peers else None,
                  link_channel_port=_port(port) if port else None)
    return patch, drop


def env_of(put: EnvPut) -> GwEnv:
    """Раздел `env` целиком — параметрами обвязки (пустое — не задано). Не по форме — `ValueError`."""
    return patch_of(put, tuple(k for k in ENV_KEYS if k in put))[0]


def model_env(env: GwEnv) -> Env:
    return Env(client_subnet=env.client_subnet, link_if=env.link_if, admin_ips=tuple(env.admin_ips or ()),
               lan_mode=bool(env.lan_mode), lan_subnets=tuple(env.lan_subnets or ()),
               peer_lan_nets=tuple(env.peer_lan_nets or ()), resolver=env.resolver,
               channel_port=env.link_channel_port)


def join_env(conf_text: str) -> GwEnv:
    """Окружение проверки конфига линка шлюза в сопряжении — см. шапку. Не разобрать — пусто."""
    try:
        conf = wgconf.parse(conf_text)
        link = ipaddress.ip_interface(wgconf.norm(conf.get("Interface", "Address"))).network
    except (wgconf.WgConfError, ValueError):
        return GwEnv()
    nets: list[Net4] = []
    for entry in wgconf.split_list(conf.get("Peer", "AllowedIPs")):
        try:
            net = ipaddress.ip_network(entry, strict=False)
        except ValueError:
            continue
        if net != link and net.version == 4:
            nets.append(Net4(str(net)))
    if not nets:
        return GwEnv()
    return GwEnv(client_subnet=nets[0], peer_lan_nets=tuple(nets[1:]) or None)

__all__ = ["FIELD", "changes", "env_of", "join_env", "model_env", "norm", "patch_of", "text_of"]
