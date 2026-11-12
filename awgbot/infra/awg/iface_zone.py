"""iface_zone.py — часть пакета awg (см. __init__): интерфейс гостевого
экземпляра — прежним путём, своими руками.

Гостевой экземпляр (резерв: бот второй стороны в зоне) к core хоста не ходит:
его интерфейс — клон в сетевом пространстве зоны, конфиг — в каталоге зоны, и
команды он исполняет сам — исполнителем зоны (`infra/zonexec.py`), файлы
читает и пишет кодом. Функции пакета выбирают путь по `config.GUEST`.
"""
from __future__ import annotations

import time as _time
from typing import Optional

from awgbot.common import config
from awgbot.infra import awg as pkg       # имена пакета — через него: их подменяют тесты, и подмена должна видеться везде
from awgbot.infra import zonexec
from awgbot.util import probenet

from .common import AwgError
from .params import _params_cache, _params_cached_at, _params_lock, PARAMS_TTL_SECONDS
from .seam import ZONE
from .parsers import _OBFUSCATION_KEYS


def add_peer(public_key: str, psk: str, ip: str, iface: Optional[str] = None) -> None:
    """Добавляет [Peer] в conf интерфейса и применяет. Идемпотентно (если pubkey
    уже есть — не дублирует). При ошибке применения восстанавливает .bak и
    поднимает AwgError — сервер остаётся консистентным, откат БД делает services."""
    pkg._validate_key(public_key)
    pkg._validate_key(psk)
    pkg._validate_ip(ip)
    path = pkg.conf_path(iface)

    with pkg.mutation_lock:
        conf = pkg.read_file(path)
        header, peers = pkg._split_conf(conf)
        if any(p["pubkey"] == public_key for p in peers):
            return                                # уже есть — нечего делать
        peers.append(pkg._peer_block(public_key, psk, ip))
        new_conf = pkg._build_conf(header, peers)

        with pkg.writing():
            pkg._backup_conf(iface)
            pkg.write_file(path, new_conf)
            try:
                pkg.apply_config(iface)
            except AwgError:
                pkg._restore_conf(iface)
                pkg.apply_config(iface)               # вернуть демон к прежнему состоянию
                raise


def remove_peer(public_key: str, iface: Optional[str] = None) -> None:
    """Убирает [Peer] с данным pubkey и применяет. Идемпотентно. Откат как в
    add_peer.

    Интерфейс здесь не формальность: во время переезда старый пир живёт в conf
    СТАРОГО интерфейса, и удаление по дефолтному пути оставило бы его работать —
    призрачный доступ у устройства, которое человек считает удалённым."""
    pkg._validate_key(public_key)
    path = pkg.conf_path(iface)
    with pkg.mutation_lock:
        conf = pkg.read_file(path)
        header, peers = pkg._split_conf(conf)
        new_peers = [p for p in peers if p["pubkey"] != public_key]
        if len(new_peers) == len(peers):
            return                                # не было — нечего делать
        new_conf = pkg._build_conf(header, new_peers)

        with pkg.writing():
            pkg._backup_conf(iface)
            pkg.write_file(path, new_conf)
            try:
                pkg.apply_config(iface)
            except AwgError:
                pkg._restore_conf(iface)
                pkg.apply_config(iface)
                raise


def read_server_params(force: bool = False, iface: Optional[str] = None) -> dict:
    """Всё, что нужно генератору конфигов: обфускация + ListenPort, серверный
    pubkey, общий psk. Читается ЖИВЫМ с сервера, но кэшируется ПО ИНТЕРФЕЙСУ:
    одно чтение на TTL/инвалидацию вместо нескольких на каждую генерацию.

    Интерфейс обязателен по смыслу, хоть и необязателен по сигнатуре: параметры
    у каждого свои, и выдать конфиг нового пира со старым портом и старым
    серверным ключом — значит выдать нерабочий конфиг, который выглядит рабочим.

    Публичный ключ ВЫВОДИТСЯ из приватного, а не читается из файла рядом.
    Раньше его брали из wireguard_server_public_key.key — файла, который
    живёт своей жизнью. Файл и конфиг могут разойтись: смена
    серверного ключа без правки файла разослала бы всем конфиги с ЧУЖИМ
    публичным ключом, и заметили бы это только при первом переподключении.
    Вывод из PrivateKey исключает расхождение по построению."""
    name = pkg.iface_of(iface)
    path = pkg.conf_path(name)
    with _params_lock:
        cached = _params_cache.get(name)
        if (not force and cached is not None
                and _time.time() - _params_cached_at.get(name, 0.0) < PARAMS_TTL_SECONDS):
            return dict(cached)

    # PSK общий на сервер, а не на интерфейс: пиры создаёт бот, и ключ у них один.
    # Нечитаемый конфиг — пустой (отказ ниже — словами о закрытом ключе), нечитаемый
    # ключ — отказ чтения: так было, пока оба файла читал один сценарий оболочки
    try:
        conf = pkg.read_file(str(path))
    except AwgError:
        conf = ""
    psk = pkg.read_file(str(config.PSK_PATH))
    priv = pkg._extract_param(conf, "PrivateKey")
    if not priv:
        raise AwgError(f"В {path} нет PrivateKey — публичный ключ не вывести")
    params = pkg.parse_interface_params(conf)
    result = {
        "obfuscation": {k: params.get(k, "") for k in _OBFUSCATION_KEYS},
        "listen_port": int(params.get("ListenPort", config.SERVER_PORT)),
        "server_pubkey": pkg.pubkey_of(priv),
        "psk": psk.strip(),
    }
    with _params_lock:
        _params_cache[name] = dict(result)
        _params_cached_at[name] = _time.time()
    return result


def read_occupied_ips(iface: Optional[str] = None) -> set[str]:
    """Занятые IP из живого conf (для аллокатора). У каждого интерфейса своя
    подсеть, поэтому и занятость своя."""
    return pkg.parse_occupied_ips(pkg.read_file(pkg.conf_path(iface)))


def show_dump(iface: Optional[str] = None) -> list[dict]:
    """awg show <if> dump → распарсенный список пиров.

    Единственное место, где интерфейс нужен по существу: счётчики и хендшейки
    живут в ядре по интерфейсам, и опрос одного не увидит пиров другого."""
    out = zonexec.run(["awg", "show", pkg.iface_of(iface), "dump"], timeout=15, check=True,
                      errors=ZONE).stdout.decode(errors="replace")
    return pkg.parse_dump(out)


def awg_responding() -> bool:
    """awg show awg0 отвечает без ошибки = демон жив."""
    try:
        zonexec.run(["awg", "show", config.AWG_INTERFACE], timeout=15, check=True, errors=ZONE)
        return True
    except AwgError:
        return False


def _ip(args: list[str]) -> bool:
    try:
        return zonexec.run(["ip", *args], timeout=10).returncode == 0
    except (OSError, zonexec.Timeout):
        return False


def ensure_second_address(cidr: str, iface: Optional[str] = None) -> bool:
    """Второй адрес на интерфейсе: в конфиге (отдельной строкой) и на живом
    интерфейсе. True — конфиг изменился."""
    name = pkg.iface_of(iface)
    path = pkg.conf_path(name)
    changed = False
    with pkg.mutation_lock:
        conf = pkg.read_file(path)
        new_conf, added = pkg.with_second(conf, cidr)
        if added:
            with pkg.writing():
                pkg._backup_conf(iface)
                pkg.write_file(path, new_conf)
            changed = True
    _ip(["addr", "replace", cidr, "dev", name])
    return changed


def drop_second_address(cidr: str, iface: Optional[str] = None) -> bool:
    name = pkg.iface_of(iface)
    path = pkg.conf_path(name)
    changed = False
    with pkg.mutation_lock:
        conf = pkg.read_file(path)
        new_conf, dropped = pkg.without(conf, cidr)
        if dropped:
            with pkg.writing():
                pkg._backup_conf(iface)
                pkg.write_file(path, new_conf)
            changed = True
    _ip(["addr", "del", cidr, "dev", name])
    return changed


def conf_view(iface: Optional[str] = None) -> tuple[list[str], list[dict]]:
    """Вид конфига интерфейса без ключей — гость читает свой конфиг сам."""
    header, peers = pkg._split_conf(pkg.read_file(pkg.conf_path(iface)))
    found = [{"pubkey": p["pubkey"],
              "allowed": [ln.split("=", 1)[1].strip() for ln in p["lines"] if ln.strip().startswith("AllowedIPs")]}
             for p in peers if p["pubkey"]]
    return probenet.iface_addrs(header), found
