"""params.py — часть пакета awg (см. __init__): живые параметры сервера с кэшем по
интерфейсу, занятые адреса, автодетект топологии, генерация ключей."""
from __future__ import annotations

import re
import threading
import time as _time
from typing import Optional

from awgbot.common import config
from awgbot.infra import awg as pkg       # имена пакета — через него: их подменяют тесты, и подмена должна видеться везде

from awgbot.infra import coreclient
from awgbot.proto.errors import RemoteError

from .common import AwgError, refused
from .parsers import _OBFUSCATION_KEYS


# ─────────────────────────────────────────────────────────────────────────────
# Чтение живых параметров сервера
# ─────────────────────────────────────────────────────────────────────────────

_FIRST_ADDR = re.compile(r"\s*(\d{1,3}(?:\.\d{1,3}){3})/\d+")

# Кэш серверных параметров: обфускация/pubkey/psk/порт фактически статичны
# (меняются только при переустановке сервера). TTL — предохранитель, основная
# инвалидация — от вотчдога при внешнем изменении awg0.conf.
_params_lock = threading.Lock()
# Кэш серверных параметров — ПО ИНТЕРФЕЙСУ. Одиночного кэша хватало, пока
# интерфейс был один; на время переезда их два, и общий кэш отдавал бы параметры
# старого сервера для конфигов нового: чужой порт, чужой pubkey, чужая
# обфускация. Отказ при этом молчаливый — превью выглядит нормально, а не
# подключается никто.
_params_cache: dict[str, dict] = {}
_params_cached_at: dict[str, float] = {}
PARAMS_TTL_SECONDS = 600


def iface_of(iface: Optional[str] = None) -> str:
    """Имя интерфейса: пустое/None — интерфейс по умолчанию. Единая точка
    разрешения для всего кода, чтобы конвенция «пустое = дефолт» жила в одном
    месте, а не размножалась по вызовам."""
    return iface or config.AWG_INTERFACE


def conf_path(iface: Optional[str] = None) -> str:
    """Путь к conf интерфейса. Дефолтный берём из config.CONF_PATH — он может
    быть переопределён иначе, чем по шаблону."""
    name = pkg.iface_of(iface)
    return config.CONF_PATH if name == config.AWG_INTERFACE \
        else f"{config.AWG_DIR}/{name}.conf"


def invalidate_server_params(iface: Optional[str] = None) -> None:
    """Сброс кэша (зовёт вотчдог при внешнем изменении файлов). Без аргумента —
    все интерфейсы: вотчдог знает, что файл менялся, но не всегда какой."""
    with _params_lock:
        if iface is None:
            _params_cache.clear()
            _params_cached_at.clear()
        else:
            name = pkg.iface_of(iface)
            _params_cache.pop(name, None)
            _params_cached_at.pop(name, None)


def read_server_params(force: bool = False, iface: Optional[str] = None) -> dict:
    """Всё, что нужно генератору конфигов: обфускация + ListenPort, серверный
    pubkey, общий psk. Читается ЖИВЫМ с сервера, но кэшируется ПО ИНТЕРФЕЙСУ:
    один вызов на TTL/инвалидацию вместо нескольких на каждую генерацию.

    Интерфейс обязателен по смыслу, хоть и необязателен по сигнатуре: параметры
    у каждого свои, и выдать конфиг нового пира со старым портом и старым
    серверным ключом — значит выдать нерабочий конфиг, который выглядит рабочим.

    Параметры интерфейса отдаёт core. Публичный ключ он ВЫВОДИТ из закрытого, а
    не читает из файла рядом: файл и конфиг могли бы разойтись, и всем ушли бы
    конфиги с чужим публичным ключом. Сам закрытый ключ сюда не приходит; общий
    ключ сервера (PSK) — приходит: он идёт в конфиг каждого устройства."""
    if config.GUEST:
        return zone.read_server_params(force, iface)
    name = pkg.iface_of(iface)
    with _params_lock:
        cached = _params_cache.get(name)
        if (not force and cached is not None
                and _time.time() - _params_cached_at.get(name, 0.0) < PARAMS_TTL_SECONDS):
            return dict(cached)
    try:
        got = coreclient.iface().params(name)
    except RemoteError as e:
        raise refused(f"параметры интерфейса {name}", e) from None
    opts = {o.key: o.value for o in got.opts}
    # PSK общий на сервер, а не на интерфейс: пиры создаёт бот, и ключ у них один. Файл — в каталоге
    # AWG (root): его отдаёт служба хоста; не отдала — конфиг устройства не собирается вовсе
    try:
        psk = coreclient.iface().psk()
    except RemoteError as e:
        raise refused("общий ключ сервера", e) from None
    result = {
        "obfuscation": {k: opts.get(k, "") for k in _OBFUSCATION_KEYS},
        "listen_port": int(got.port or config.SERVER_PORT),
        "server_pubkey": got.pub,
        "psk": str(psk),
    }
    with _params_lock:
        _params_cache[name] = dict(result)
        _params_cached_at[name] = _time.time()
    return result


def read_occupied_ips(iface: Optional[str] = None) -> set[str]:
    """Занятые IP из живого conf (для аллокатора). У каждого интерфейса своя
    подсеть, поэтому и занятость своя."""
    if config.GUEST:
        return zone.read_occupied_ips(iface)
    name = pkg.iface_of(iface)
    try:
        lines = coreclient.iface().allowed(name)
    except RemoteError as e:
        raise refused(f"пиры конфига {name}", e) from None
    # адрес берётся как записан (первый в каждой строке AllowedIPs): приведение к сети
    # превратило бы `10.8.1.5/24` в `10.8.1.0`, и занятым считался бы не тот адрес.
    # Строки — всех пиров, и с ключом не по форме: его адрес в конфиге тоже занят
    out: set[str] = set()
    for line in lines:
        m = _FIRST_ADDR.match(line)
        if m is not None:
            out.add(m.group(1))
    return out


def detect_topology() -> dict:
    """Автодетект топологии из ЖИВОГО конфига интерфейса — для установщика,
    чтобы не спрашивать у пользователя то, что уже настроено в сервисе.

    Возвращает {"listen_port": int|None, "subnet_prefix": str|None,
    "subnet_cidr": str|None}. Любое поле None, если не удалось прочитать
    (конфига нет / ключа нет / бот ставится ДО awg) — тогда установщик
    спросит вручную.
    """
    out: dict = {"listen_port": None, "subnet_prefix": None, "subnet_cidr": None}
    try:
        # файл — чтением, без программы и без службы хоста: установщик зовёт это ДО запуска служб
        with open(config.CONF_PATH, "rb") as src:
            conf = src.read().decode(errors="replace")
    except OSError:
        return out

    port = pkg._extract_param(conf, "ListenPort")
    if port and port.isdigit():
        out["listen_port"] = int(port)

    # Address = 10.8.1.0/24 (серверный адрес интерфейса) → префикс + CIDR.
    from awgbot.util import probenet
    # может быть список v4,v6; адрес блока зондов кворума (util/probenet) — не подсеть пользователей
    first = probenet.primary_addr(probenet.iface_addrs(conf))
    if first:
        ippart = first.split("/")[0]
        octs = ippart.split(".")
        if len(octs) == 4 and all(o.isdigit() for o in octs):
            out["subnet_prefix"] = ".".join(octs[:3])
            out["subnet_cidr"] = f"{'.'.join(octs[:3])}.0/24"
    return out


# ─────────────────────────────────────────────────────────────────────────────
# Генерация ключей
# ─────────────────────────────────────────────────────────────────────────────

def gen_keypair() -> tuple[str, str]:
    """Пара (закрытый, открытый) — base64, как в конфигах. Считается в самом
    процессе (`util/wgkeys`, та же Curve25519, что у `awg genkey`/`awg pubkey`):
    закрытый ключ не касается диска и не уходит ни в какой другой процесс."""
    from awgbot.util import wgkeys
    priv, pub = wgkeys.keypair()
    pkg._validate_key(pub)
    return priv, pub


def pubkey_of(private_key: str) -> str:
    """priv → pub (гостевой экземпляр: открытый ключ сервера из закрытого его конфига).
    Считается в самом процессе тем же модулем, что пара ключей (`util/wgkeys`): программа
    ради ключа не запускается, и закрытый ключ не уходит в другой процесс. Не ключ —
    `AwgError`, как прежде отказ `awg pubkey`."""
    from awgbot.util import wgkeys
    try:
        return wgkeys.pubkey_of(private_key)
    except ValueError:
        raise AwgError("Закрытый ключ сервера не по форме — публичный ключ не вывести") from None


from . import iface_zone as zone  # noqa: E402 — прежний путь гостя берёт отсюда кэш параметров
