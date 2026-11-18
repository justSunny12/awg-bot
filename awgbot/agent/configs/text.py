"""text.py — текст конфига устройства и строка `AllowedIPs`.

Обфускация, ключ сервера, общий ключ и порт приходят живыми — параметрами того интерфейса, на котором
стоит пир (`Iface`). Всё, что задаёт установка (адрес сервера, DNS для интерфейса пира, MTU,
раздельный туннель, идентификатор протокола), приходит снимком `Site`: его собирают при каждой
выдаче, поэтому правка из чата попадает в следующую же ссылку без перезапуска.
"""
from __future__ import annotations

import ipaddress
from dataclasses import dataclass
from typing import Iterable, Mapping

from awgbot.agent.configs.model import OBF_OPTIONAL, OBF_ORDER


@dataclass(frozen=True)
class Site:
    """Что задаёт установка — снимок в момент выдачи. `host` и `server_name` уходят в JSON ссылки как
    заданы; `mtu` и `keepalive` — строкой, как их печатает конфиг (keepalive бывает диапазоном
    «25-35»); `allowed_ips` — строка AllowedIPs для всех, байт в байт; `dns1`, `dns2` и
    `protocol_id` — уже для интерфейса пира (у двойников окна переезда свои)."""
    host: str
    server_name: str
    dns1: str
    dns2: str
    mtu: str
    keepalive: str
    allowed_ips: str
    protocol_id: str


@dataclass(frozen=True)
class Iface:
    """Параметры интерфейса пира: обфускация, порт, ключ сервера, общий ключ. `port` уходит в JSON
    ссылки как задан (в эталоне — число)."""
    obfuscation: Mapping[str, str]
    port: int
    server_pubkey: str
    psk: str


def conf_text(site: Site, private_key: str, address: str, params: Iface, include_mtu: bool, admin_dns: str = "",
              extra_nets: Iterable[str] = ()) -> str:
    """Текст конфига устройства. `admin_dns` — адрес резолвера администратора: устройству администратора он
    идёт в оба поля DNS и, при раздельном туннеле, в AllowedIPs; `extra_nets` — пространство адресов в
    туннеле, тоже в AllowedIPs при раздельном туннеле (`allowed_ips_for`).

    Пустой второй адрес DNS: в отдельном .conf строка `DNS` несёт один адрес (висящая запятая — не адрес, и
    не каждый клиент её глотает); во встроенном конфиге второе поле остаётся пустым, как его собирает
    приложение из своего шаблона.

    `include_mtu` выбирает ВАРИАНТ, а не одну строку: True — отдельный .conf для файлового импорта,
    False — встроенный в vpn:// (точный эталон приложения). Отсюда два отличия, и оба следуют из
    варианта: строка MTU и обращение с пустыми параметрами протокола.

    ПУСТЫЕ ПАРАМЕТРЫ ПРОТОКОЛА печатаются только во встроенный конфиг. Эталон приложения содержит
    `I2 = ` … `I5 = ` пустыми, телефон это глотает — а `awg setconf` на любом линуксовом клиенте
    падает с «Line unrecognized» и не поднимает интерфейс вовсе: выданный .conf не годился бы ни для
    роутера, ни для второго сервера, ни для шлюза. Отсутствие ключа и пустое значение для awg значат
    одно и то же, поэтому пропуск ничего не меняет по смыслу. Во встроенный конфиг они по-прежнему
    идут: формат vpn:// заморожен и обязан воспроизводить эталон байт в байт."""
    dns1, dns2 = (admin_dns, admin_dns) if admin_dns else (site.dns1, site.dns2)
    lines = [
        "[Interface]",
        f"Address = {address}/32",
        f"DNS = {dns1}" if include_mtu and not dns2 else f"DNS = {dns1}, {dns2}",
        f"PrivateKey = {private_key}",
    ]
    if include_mtu:
        lines.append(f"MTU = {site.mtu}")
    for k in OBF_ORDER:
        v = params.obfuscation.get(k, "")
        empty = not str(v).strip()
        if empty and (include_mtu or k in OBF_OPTIONAL):
            continue
        lines.append(f"{k} = {v}")
    lines += [
        "",
        "[Peer]",
        f"PublicKey = {params.server_pubkey}",
        f"PresharedKey = {params.psk}",
        f"AllowedIPs = {allowed_ips_for(site.allowed_ips, admin_dns, extra_nets)}",
        f"Endpoint = {site.host}:{params.port}",
        f"PersistentKeepalive = {site.keepalive}",
        "",
    ]
    return "\n".join(lines)


def _base_v4(allowed: str) -> tuple[list[str], list[ipaddress.IPv4Network]]:
    """(записи `allowed_ips` к одному виду, их сети IPv4)."""
    toks = [t.strip() for t in str(allowed).split(",") if t.strip()]
    nets: list[ipaddress.IPv4Network] = []
    for tok in toks:
        try:
            net = ipaddress.ip_network(tok, strict=False)
        except ValueError:
            continue
        if isinstance(net, ipaddress.IPv4Network):
            nets.append(net)
    return toks, nets


def split_tunnel(allowed: str) -> bool:
    """Раздельный туннель: `allowed_ips` не покрывает весь IPv4 одной строкой (0.0.0.0/0). Полный туннель
    адреса в туннеле и резолвер администратора покрывает и так."""
    _toks, nets = _base_v4(allowed)
    return not any(n.prefixlen == 0 for n in nets)


def extra_needed(allowed: str, extra_nets: Iterable[str] | None) -> list[str]:
    """Какие из `extra_nets` база `allowed_ips` не покрывает — их `allowed_ips_for` и допишет. Пусто —
    конфиг устройства администратора от них не меняется (полный туннель)."""
    _toks, nets = _base_v4(allowed)
    out: list[str] = []
    for raw in extra_nets or ():
        try:
            net = ipaddress.IPv4Network(str(raw), strict=False)
        except ValueError:
            continue
        if not any(net.subnet_of(n) for n in nets):
            out.append(str(net))
            nets.append(net)
    return out


def allowed_ips_for(allowed: str, admin_dns: str = "", extra_nets: Iterable[str] | None = ()) -> str:
    """Строка AllowedIPs конфига устройства. Устройству администратора при раздельном туннеле
    дописываются `extra_nets` (пространство адресов в туннеле локальных сетей шлюзов) и /32 резолвера
    администратора, если их не покрывает база (с `extra_nets`): иначе запросы к ним не ушли бы в туннель
    — адреса лежат вне подсети пользователей. Резолвер в служебной /16 пространства — /32 не нужен.
    Ничего не дописано и резолвера нет — строка из настройки как есть, байт в байт."""
    base = str(allowed)
    added = extra_needed(allowed, extra_nets)
    if not admin_dns and not added:
        return base
    toks, nets = _base_v4(allowed)               # «a, » и «a,b» — к одному виду
    toks += added
    nets += [ipaddress.IPv4Network(n) for n in added]
    if admin_dns:
        ip: ipaddress.IPv4Address | None
        try:
            ip = ipaddress.IPv4Address(admin_dns)
        except ValueError:
            ip = None
        if ip is not None and not any(ip in n for n in nets):
            toks.append(f"{ip}/32")
    return ", ".join(toks)


__all__ = ["Iface", "Site", "allowed_ips_for", "conf_text", "extra_needed", "split_tunnel"]
