"""vpn.py — ссылка `vpn://` для приложения AmneziaVPN.

Формат доказан живым подключением телефона:
    vpn:// + urlsafe_b64( [4 байта big-endian длины несжатого JSON] + zlib(JSON) )

Встроенный в vpn:// конфиг воспроизводит эталон приложения точно (без строки MTU — приложение берёт
mtu из JSON-поля); отдельный .conf (файловый импорт) включает MTU, т.к. там JSON-поля нет.
"""
from __future__ import annotations

import base64
import json
import zlib
from typing import Iterable, Mapping

from awgbot.agent.configs.model import OBF_OPTIONAL, OBF_ORDER
from awgbot.agent.configs.text import Iface, Site, conf_text


def obf_fields(obf: Mapping[str, str]) -> dict[str, str]:
    """Параметры протокола для JSON-структуры vpn://.

    Необязательные ключи с пустым значением ПРОПУСКАЕМ. Структура заморожена и обязана воспроизводить
    эталон приложения: пока сервер их не задаёт, лишняя пара `"RandomTrailers": ""` меняла бы ссылку у
    всех, ничего при этом не давая. Прочие пустые (I2–I5) эталон печатает, и их мы печатаем тоже."""
    return {k: obf.get(k, "") for k in OBF_ORDER if not (k in OBF_OPTIONAL and not str(obf.get(k, "")).strip())}


def subnet_of(address: str) -> str:
    """«10.9.1.2» → «10.9.1.0» — адрес СЕТИ устройства (не сервера: у новых установок сервер занимает
    .1, у прежней раскладки — .0)."""
    return address.rsplit(".", 1)[0] + ".0"


def last_config(site: Site, private_key: str, public_key: str, address: str, params: Iface,
                embedded_conf: str) -> str:
    lc = {
        **obf_fields(params.obfuscation),
        "allowed_ips": ["0.0.0.0/0", "::/0"],
        "clientId": public_key,
        "client_ip": address,
        "client_priv_key": private_key,
        "client_pub_key": public_key,
        "config": embedded_conf,
        "hostName": site.host,
        "mtu": site.mtu,
        "persistent_keep_alive": site.keepalive,
        "port": params.port,                   # число (как в эталоне)
        "psk_key": params.psk,
        "server_pub_key": params.server_pubkey,
    }
    return json.dumps(lc, indent=4, ensure_ascii=False)


def vpn_json(site: Site, private_key: str, public_key: str, address: str, params: Iface, admin_dns: str = "",
             extra_nets: Iterable[str] = ()) -> dict[str, object]:
    embedded = conf_text(site, private_key, address, params, include_mtu=False, admin_dns=admin_dns,
                         extra_nets=extra_nets)
    awg_block = {
        **obf_fields(params.obfuscation),
        "last_config": last_config(site, private_key, public_key, address, params, embedded),
        "port": str(params.port),
        "protocol_version": "2",
        # Подсеть берётся ИЗ АДРЕСА устройства, а не из настройки: интерфейсов может быть два, и у
        # второго своя подсеть. Значение установки назвало бы переехавшему устройству чужую сеть — и
        # назвало бы навсегда, поле вморожено в выданную ссылку. Для старой подсети выдача при этом
        # побайтово прежняя: адрес оттуда даёт ровно её.
        "subnet_address": subnet_of(address),
        "transport_proto": "udp",
    }
    # Поля containers / container / defaultContainer — формат импорта приложения; значение —
    # идентификатор протокола, зашитый в выданные ссылки: поменяй его — приложение перестанет опознавать
    # профили у всех разом. В окне смены поколения у второго интерфейса он свой.
    dns1, dns2 = (admin_dns, admin_dns) if admin_dns else (site.dns1, site.dns2)
    return {
        "containers": [{"awg": awg_block, "container": site.protocol_id}],
        "defaultContainer": site.protocol_id,
        "description": site.server_name,
        "dns1": dns1,
        "dns2": dns2,
        "hostName": site.host,
    }


def encode(obj: Mapping[str, object]) -> str:
    """Словарь → строка vpn:// (формат qCompress: 4 байта длины + zlib)."""
    payload = json.dumps(obj, ensure_ascii=False).encode("utf-8")
    # уровень 8: для разбора на стороне приложения уровень не важен (zlib самоописателен), фиксируем
    # компактный уровень ради стабильного размера
    compressed = zlib.compress(payload, 8)
    blob = len(payload).to_bytes(4, "big") + compressed
    return "vpn://" + base64.urlsafe_b64encode(blob).decode().rstrip("=")


def decode(link: str) -> dict[str, object]:
    """Строка vpn:// → словарь. Не по форме — `ValueError` (текст — код, слова — у показа)."""
    link = link.strip()
    if not link.startswith("vpn://"):
        raise ValueError("vpn_prefix")
    s = link[len("vpn://"):]
    try:
        raw = base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))
        out = json.loads(zlib.decompress(raw[4:]))
    except (ValueError, zlib.error) as e:
        raise ValueError("vpn_shape") from e
    if not isinstance(out, dict):
        raise ValueError("vpn_shape")
    return out


def generate(site: Site, private_key: str, public_key: str, address: str, params: Iface, admin_dns: str = "",
             extra_nets: Iterable[str] = ()) -> tuple[str, str]:
    """Конфиг устройства обоими видами: (.conf с MTU, строка vpn://). `address` — IP без маски;
    `admin_dns` — резолвер администратора устройству администратора (не шлюзовому): DNS в оба поля и /32
    в AllowedIPs при раздельном туннеле; `extra_nets` — сети, которые устройство администратора при
    раздельном туннеле обязано вести в туннель."""
    conf = conf_text(site, private_key, address, params, include_mtu=True, admin_dns=admin_dns,
                     extra_nets=extra_nets)
    return conf, encode(vpn_json(site, private_key, public_key, address, params, admin_dns, extra_nets))


__all__ = ["decode", "encode", "generate", "last_config", "obf_fields", "subnet_of", "vpn_json"]
