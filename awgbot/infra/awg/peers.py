"""peers.py — часть пакета awg (см. __init__): добавление и удаление пира.

Пиров в конфиг интерфейса и в ядро кладёт core (`core/iface`): он один правит
файл и приводит к нему ядро, а закрытый ключ интерфейса за его пределы не
выходит. Гостевой экземпляр (`config.GUEST`) к core хоста не ходит и делает
это сам, прежним путём (`iface_zone.py`); его же — применение конфига и
копия рядом (`apply_config`, `_backup_conf`, `_restore_conf`)."""
from __future__ import annotations

from typing import Optional

from awgbot.common import config
from awgbot.infra import awg as pkg       # имена пакета — через него: их подменяют тесты, и подмена должна видеться везде

from awgbot.core.iface.model import Peer
from awgbot.infra import coreclient
from awgbot.proto.errors import RemoteError

from . import iface_zone as zone
from .common import refused


# ─────────────────────────────────────────────────────────────────────────────
# Применение конфига (syncconf, без рестарта — не рвёт активных)
# ─────────────────────────────────────────────────────────────────────────────

def apply_config(iface: Optional[str] = None) -> None:
    """awg syncconf <if> <(awg-quick strip <if>.conf) — на живую.
    Через временный файл (не process substitution) → работает в любом shell.
    Предупреждение 'world accessible' от strip идёт в stderr и безвредно.

    Файл кладём РЯДОМ С КОНФИГОМ и с маской 077, а не в /tmp с фиксированным
    именем. В нём приватный ключ сервера, и редирект создал бы его с обычной
    маской — читаемым всеми: ключ ложился бы в общий /tmp на каждое добавление
    устройства. Предсказуемое имя там же открывает подмену симлинком: редирект
    от root записал бы куда указано.
    Каталог AWG_DIR — 700 и наш.
    """
    name = pkg.iface_of(iface)
    script = (
        'umask 077; tmp=$(mktemp "$1/.strip.XXXXXX") || exit 1; '
        'awg-quick strip "$2" > "$tmp" 2>/dev/null && '
        'awg syncconf "$3" "$tmp"; '
        'rc=$?; rm -f "$tmp"; exit $rc'
    )
    pkg._exec_sh(script, str(config.AWG_DIR), pkg.conf_path(name), name)


def _backup_conf(iface: Optional[str] = None) -> None:
    path = pkg.conf_path(iface)
    pkg._exec(["cp", path, path + ".bak"])


def _restore_conf(iface: Optional[str] = None) -> None:
    path = pkg.conf_path(iface)
    pkg._exec(["cp", path + ".bak", path])


# ─────────────────────────────────────────────────────────────────────────────
# Добавление / удаление пира
# ─────────────────────────────────────────────────────────────────────────────

def add_peer(public_key: str, psk: str, ip: str, iface: Optional[str] = None) -> None:
    """Пир — в конфиг интерфейса и в ядро, без перезапуска интерфейса.
    Идемпотентно (ключ уже записан — ничего не меняется). Ядро не приняло —
    core возвращает прежний конфиг, здесь AwgError: сервер остаётся
    согласованным, откат базы делает services."""
    if config.GUEST:
        return zone.add_peer(public_key, psk, ip, iface)
    pkg._validate_key(public_key)
    pkg._validate_key(psk)
    pkg._validate_ip(ip)
    name = pkg.iface_of(iface)
    with pkg.mutation_lock, pkg.writing():            # файл правит core, но для вотчдога это наша запись
        try:
            coreclient.iface().peer_put(name, Peer(public_key, psk, (f"{ip}/32",)))
        except RemoteError as e:
            raise refused(f"добавление пира на {name}", e) from None


def remove_peer(public_key: str, iface: Optional[str] = None) -> None:
    """Пир — из конфига интерфейса и из ядра. Идемпотентно.

    Интерфейс здесь не формальность: во время переезда старый пир живёт в conf
    СТАРОГО интерфейса, и удаление по дефолтному пути оставило бы его работать —
    призрачный доступ у устройства, которое человек считает удалённым."""
    if config.GUEST:
        return zone.remove_peer(public_key, iface)
    pkg._validate_key(public_key)
    name = pkg.iface_of(iface)
    with pkg.mutation_lock, pkg.writing():
        try:
            coreclient.iface().peer_del(name, public_key)
        except RemoteError as e:
            raise refused(f"удаление пира с {name}", e) from None
