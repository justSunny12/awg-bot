"""build.py — сборка конфига устройства и ссылки vpn://.

Формат vpn:// доказан живым подключением телефона на Этапе 1:
    vpn:// + urlsafe_b64( [4 байта big-endian длины несжатого JSON] + zlib(JSON) )

Встроенный в vpn:// конфиг воспроизводит эталон приложения точно (без строки MTU —
приложение берёт mtu из JSON-поля). Отдельный .conf (файловый импорт) включает
MTU = 1376, т.к. там JSON-поля нет.

Обфускация, ключ сервера, общий ключ и порт приходят живыми — параметрами того
интерфейса, на котором стоит пир (`Iface`). Всё, что задаёт установка (адрес
сервера, DNS, MTU, раздельный туннель, окно переезда), приходит снимком `Site`:
сборщик его читает при каждой выдаче, поэтому правка из чата попадает в
следующую же ссылку без перезапуска.
"""
from __future__ import annotations

import base64
import ipaddress
import json
import zlib
from dataclasses import dataclass
from typing import Final, Iterable, Mapping

# Порядок обфускейт-параметров, как в [Interface] конфига устройства (эталон приложения).
# Тот же набор из 16 ключей извлекается из сервера в awg._OBFUSCATION_KEYS — при
# правке синхронизировать оба (общего источника нет намеренно: здесь важен ПОРЯДОК
# вывода в конфиг, там — множество извлекаемых из сервера ключей).
# Порядок и написание сверены с ИСХОДНИКАМИ приложения 5.0.1.5 —
# client/core/utils/constants/configKeys.h, функция awgProtocolKeys(). Не с
# образцом конфига: образец показывает один случай, а список в коде — все.
OBF_ORDER: Final = ["Jc", "Jmin", "Jmax", "S1", "S2", "S3", "S4",
                    "H1", "H2", "H3", "H4", "I1", "I2", "I3", "I4", "I5",
                    "HeaderProtectionKey", "ContentPaddingAddition",
                    "RekeyAfterTime", "RekeyTimeout", "RejectAfterTime",
                    "KeepaliveTimeout", "MaxHandshakeAttempts",
                    "RandomTrailers", "DisableCookies"]

# Ключи, которых у прежнего сервера нет вовсе. Приложение печатает их ТОЛЬКО
# непустыми (AwgClientConfig::toJson — `if (!x.isEmpty())` на каждом), и мы
# делаем так же: пустое значит «сервер их не задаёт».
#
# Отсюда главное свойство правки — инертность: пока серверный конфиг прежний,
# выдача побайтово та же, что была, и выкатывать её можно задолго до переезда.
# Появится ключ на сервере — поедет обеим формам сразу. Разъехаться им нельзя:
# половина людей импортирует ссылкой, половина файлом.
#
# DisableCookies сюда ВХОДИТ, хотя он односторонний и клиенту сам по себе не
# нужен. Довод не в пользе, а в точности: приложение кладёт его в конфиг
# устройства, а формат обязан воспроизводить эталон. Вреда от него нет — клиент
# cookie-ответы и так почти не шлёт.
#
# I2–I5 остаются в списке обязательных: наш образец печатал их пустыми, и мы
# печатаем. Приложение 5.0.1.5 их при пустоте опускает, но читатель
# (fromJson → toString) отсутствующий ключ отдаёт пустой строкой, так что обе
# формы для него тождественны, и менять выдачу ради косметики незачем.
OBF_OPTIONAL: Final = {"HeaderProtectionKey", "ContentPaddingAddition",
                       "RekeyAfterTime", "RekeyTimeout", "RejectAfterTime",
                       "KeepaliveTimeout", "MaxHandshakeAttempts",
                       "RandomTrailers", "DisableCookies"}


@dataclass(frozen=True)
class Site:
    """Что задаёт установка — снимок в момент выдачи.

    `host` и `server_name` уходят в JSON ссылки как заданы (тип значения
    настройки сохраняется); `mtu` и `keepalive` — строкой, как их печатает
    конфиг (keepalive бывает диапазоном «25-35»). `allowed_ips` — строка
    AllowedIPs для всех, байт в байт. Окно переезда: `migration_iface` —
    интерфейс переезда (пусто — окна нет), у его пиров свой резолвер
    `migration_dns` (пусто — общий) и свой идентификатор протокола
    `migration_protocol_id`."""
    host: str
    server_name: str
    dns1: str
    dns2: str
    mtu: str
    keepalive: str
    allowed_ips: str
    protocol_id: str
    migration_iface: str = ""
    migration_dns: str = ""
    migration_protocol_id: str = ""


@dataclass(frozen=True)
class Iface:
    """Параметры интерфейса пира: обфускация, порт, ключ сервера, общий ключ.
    `port` уходит в JSON ссылки как задан (в эталоне — число)."""
    obfuscation: Mapping[str, str]
    port: int
    server_pubkey: str
    psk: str


# ─────────────────────────────────────────────────────────────────────────────
# Построение .conf устройства
# ─────────────────────────────────────────────────────────────────────────────

def conf_text(site: Site, private_key: str, address: str, obf: Mapping[str, str], server_pubkey: str,
              psk: str, host: str, port: int, include_mtu: bool, iface: str = "", admin_dns: str = "",
              extra_nets: Iterable[str] = ()) -> str:
    """Текст конфига устройства. admin_dns — адрес резолвера админа: устройству
    админа он идёт в оба поля DNS и, при раздельном туннеле, в AllowedIPs;
    extra_nets — пространство адресов в туннеле, тоже в AllowedIPs при
    раздельном туннеле (allowed_ips_for).

    include_mtu выбирает ВАРИАНТ, а не одну строку: True — отдельный .conf для
    файлового импорта, False — встроенный в vpn:// (точный эталон приложения).
    Отсюда два отличия, и оба следуют из варианта: строка MTU и обращение с
    пустыми обфускейт-полями.

    ПУСТЫЕ ОБФУСКЕЙТ-ПОЛЯ печатаются только во встроенный конфиг. Эталон
    приложения содержит `I2 = ` … `I5 = ` пустыми, телефон это глотает — а
    `awg setconf` на любом линуксовом клиенте падает с «Line unrecognized» и не
    поднимает интерфейс вовсе. То есть выданный ботом .conf не годился ни для
    роутера, ни для второго сервера, ни для шлюза. Отсутствие ключа и пустое
    значение для awg значат одно и то же, поэтому пропуск ничего не меняет по
    смыслу. Во встроенный конфиг они по-прежнему идут: формат vpn:// заморожен
    и обязан воспроизводить эталон байт в байт.
    """
    dns1, dns2 = (admin_dns, admin_dns) if admin_dns else dns_for(site, iface)
    lines = [
        "[Interface]",
        f"Address = {address}/32",
        f"DNS = {dns1}, {dns2}",
        f"PrivateKey = {private_key}",
    ]
    if include_mtu:
        lines.append(f"MTU = {site.mtu}")
    for k in OBF_ORDER:
        v = obf.get(k, "")
        empty = not str(v).strip()
        if empty and (include_mtu or k in OBF_OPTIONAL):
            continue
        lines.append(f"{k} = {v}")
    lines += [
        "",
        "[Peer]",
        f"PublicKey = {server_pubkey}",
        f"PresharedKey = {psk}",
        f"AllowedIPs = {allowed_ips_for(site.allowed_ips, admin_dns, extra_nets)}",
        f"Endpoint = {host}:{port}",
        f"PersistentKeepalive = {site.keepalive}",
        "",
    ]
    return "\n".join(lines)


# ─────────────────────────────────────────────────────────────────────────────
# Построение JSON и кодирование vpn://
# ─────────────────────────────────────────────────────────────────────────────

def obf_fields(obf: Mapping[str, str]) -> dict[str, str]:
    """Обфускейт-поля для JSON-структуры vpn://.

    Ключи 3.1 с пустым значением ПРОПУСКАЕМ. Структура заморожена и обязана
    воспроизводить эталон приложения: пока сервер их не задаёт, лишняя пара
    `"RandomTrailers": ""` меняла бы ссылку у всех, ничего при этом не давая.
    Прочие пустые (I2–I5) эталон печатает, и их мы печатаем тоже.
    """
    return {k: obf.get(k, "") for k in OBF_ORDER
            if not (k in OBF_OPTIONAL and not str(obf.get(k, "")).strip())}


def build_last_config(site: Site, private_key: str, public_key: str, address: str, obf: Mapping[str, str],
                      server_pubkey: str, psk: str, host: str, port: int, embedded_conf: str) -> str:
    lc = {
        **obf_fields(obf),
        "allowed_ips": ["0.0.0.0/0", "::/0"],
        "clientId": public_key,
        "client_ip": address,
        "client_priv_key": private_key,
        "client_pub_key": public_key,
        "config": embedded_conf,
        "hostName": host,
        "mtu": site.mtu,
        "persistent_keep_alive": site.keepalive,
        "port": port,                       # int (как в эталоне)
        "psk_key": psk,
        "server_pub_key": server_pubkey,
    }
    return json.dumps(lc, indent=4, ensure_ascii=False)


def subnet_of(address: str) -> str:
    """«10.9.1.2» → «10.9.1.0» — адрес СЕТИ устройства (не сервера: у новых
    установок сервер занимает .1, у прежней раскладки — .0)."""
    return address.rsplit(".", 1)[0] + ".0"


def split_tunnel(allowed: str) -> bool:
    """Конфиги сервера с раздельным туннелем: client_config.allowed_ips не
    покрывает весь IPv4 одной строкой (0.0.0.0/0). Полный туннель адреса в
    туннеле и резолвер админа покрывает и так."""
    _toks, nets = _base_v4(allowed)
    return not any(n.prefixlen == 0 for n in nets)


def _base_v4(allowed: str) -> tuple[list[str], list[ipaddress.IPv4Network]]:
    """(записи client_config.allowed_ips к одному виду, их сети IPv4)."""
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


def extra_needed(allowed: str, extra_nets: Iterable[str] | None) -> list[str]:
    """Какие из extra_nets база client_config.allowed_ips не покрывает — их
    allowed_ips_for и допишет. Пусто — конфиг устройства админа от них не
    меняется (полный туннель)."""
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
    """Строка AllowedIPs конфига устройства. Устройству админа при раздельном
    туннеле дописываются extra_nets (пространство адресов в туннеле локальных
    сетей шлюзов, 10.240.0.0/12) и /32 резолвера админа, если их не покрывает
    база (с extra_nets): иначе запросы к ним не ушли бы в туннель — адреса
    лежат вне подсети пользователей. Резолвер админа в служебной /16 пространства —
    /32 не нужен. Ничего не дописано и резолвера админа нет — строка из
    настройки как есть, байт в байт (полный туннель покрывает всё)."""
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


def dns_for(site: Site, iface: str = "") -> tuple[str, str]:
    """DNS конфига устройства — по ИНТЕРФЕЙСУ пира, как и протокол.

    В окне переезда у двойников свой резолвер на новом интерфейсе
    (<новая подсеть>.1, ключ app.awg.migration_dns): старый адрес умрёт
    вместе со старым интерфейсом, а конфиг двойника переживёт финал. Оба поля
    на один адрес — публичный вторым номером возвращает утечку DoH."""
    if iface and site.migration_iface and iface == site.migration_iface:
        if site.migration_dns:
            return site.migration_dns, site.migration_dns
    return site.dns1, site.dns2


def protocol_id_for(site: Site, iface: str = "") -> str:
    """Идентификатор протокола для приложения — по ИНТЕРФЕЙСУ, на котором
    живёт пир.

    В окне смены поколения интерфейсов два, и у них разные протоколы: старые
    ссылки обязаны остаться со старым идентификатором (иначе приложение
    перестанет опознавать уже импортированные профили), новые — получить
    новый. Значение вморожено в каждую выданную ссылку навсегда, поэтому
    «просто взять из манифеста» для всех нельзя.
    """
    if iface and site.migration_iface and iface == site.migration_iface:
        return site.migration_protocol_id or site.protocol_id
    return site.protocol_id


def build_vpn_json(site: Site, private_key: str, public_key: str, address: str, obf: Mapping[str, str],
                   server_pubkey: str, psk: str, host: str, port: int, iface: str = "", admin_dns: str = "",
                   extra_nets: Iterable[str] = ()) -> dict[str, object]:
    embedded_conf = conf_text(
        site, private_key, address, obf, server_pubkey, psk, host, port,
        include_mtu=False, iface=iface, admin_dns=admin_dns, extra_nets=extra_nets,
    )
    last_config = build_last_config(
        site, private_key, public_key, address, obf, server_pubkey, psk,
        host, port, embedded_conf,
    )
    awg_block = {
        **obf_fields(obf),
        "last_config": last_config,
        "port": str(port),
        "protocol_version": "2",
        # Подсеть берётся ИЗ АДРЕСА устройства, а не из глобальной настройки:
        # интерфейсов может быть два, и у второго своя подсеть. Глобальное
        # значение назвало бы переехавшему устройству чужую сеть — и назвало бы
        # навсегда, поле вморожено в выданную ссылку. Для старой подсети выдача
        # при этом побайтово прежняя: адрес оттуда даёт ровно её.
        "subnet_address": subnet_of(address),
        "transport_proto": "udp",
    }
    # Поля containers / container / defaultContainer — формат импорта
    # приложения AmneziaVPN; значение — идентификатор протокола, зашитый в
    # выданные ссылки: поменяй его — приложение перестанет опознавать профили у
    # всех разом. В окне смены поколения у второго интерфейса он свой.
    protocol_id = protocol_id_for(site, iface)
    dns1, dns2 = (admin_dns, admin_dns) if admin_dns else dns_for(site, iface)
    return {
        "containers": [{"awg": awg_block, "container": protocol_id}],
        "defaultContainer": protocol_id,
        "description": site.server_name,
        "dns1": dns1,
        "dns2": dns2,
        "hostName": host,
    }


def encode_vpn(obj: Mapping[str, object]) -> str:
    """dict → строка vpn:// (Qt qCompress формат: 4 байта длины + zlib)."""
    payload = json.dumps(obj, ensure_ascii=False).encode("utf-8")
    # Уровень 8: для декодирования на стороне приложения уровень не важен (zlib
    # самоописателен), фиксируем компактный уровень ради стабильного размера.
    compressed = zlib.compress(payload, 8)
    blob = len(payload).to_bytes(4, "big") + compressed
    return "vpn://" + base64.urlsafe_b64encode(blob).decode().rstrip("=")


def decode_vpn(link: str) -> dict[str, object]:
    """Строка vpn:// → dict. Поднимает ValueError на мусоре."""
    link = link.strip()
    if not link.startswith("vpn://"):
        raise ValueError("Строка не начинается с vpn://")
    s = link[len("vpn://"):]
    try:
        raw = base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))
        out: dict[str, object] = json.loads(zlib.decompress(raw[4:]))
        return out
    except Exception as e:
        raise ValueError(f"Не удалось разобрать vpn://: {e}")


# ─────────────────────────────────────────────────────────────────────────────
# Главная точка: генерация обоих деливераблов
# ─────────────────────────────────────────────────────────────────────────────

def generate(site: Site, private_key: str, public_key: str, address: str, params: Iface, iface: str = "",
             admin_dns: str = "", extra_nets: Iterable[str] = ()) -> dict[str, str]:
    """Собирает конфиг устройства.

    address — IP без маски (например «10.8.1.4»).
    iface — интерфейс пира: от него зависит идентификатор протокола в vpn://
    (в окне смены поколения интерфейсов два, и протокол у них разный).
    admin_dns — адрес резолвера админа для устройства админа (не шлюзового):
    DNS в оба поля и /32 в AllowedIPs при раздельном туннеле; пусто — как всем.
    extra_nets — сети, которые устройство админа при раздельном туннеле
    обязано вести в туннель (пространство адресов в туннеле); пусто — как всем.

    Возвращает {"conf": <.conf текст с MTU>, "vpn": <vpn:// строка>}.
    """
    obf, port, spub, psk, host = params.obfuscation, params.port, params.server_pubkey, params.psk, site.host
    conf_standalone = conf_text(
        site, private_key, address, obf, spub, psk, host, port, include_mtu=True, iface=iface,
        admin_dns=admin_dns, extra_nets=extra_nets,
    )
    vpn_obj = build_vpn_json(
        site, private_key, public_key, address, obf, spub, psk, host, port, iface, admin_dns, extra_nets,
    )
    return {"conf": conf_standalone, "vpn": encode_vpn(vpn_obj)}
