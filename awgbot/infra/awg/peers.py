"""peers.py — часть пакета awg (см. __init__): добавление и удаление пира.

Пиров в конфиг интерфейса и в ядро кладёт core (`core/iface`): он один правит
файл и приводит к нему ядро, а закрытый ключ интерфейса за его пределы не
выходит. Гостевой экземпляр (`config.GUEST`) к core хоста не ходит и делает
это сам, прежним путём (`iface_zone.py`); его же — применение конфига и
копия рядом (`apply_config`, `_backup_conf`, `_restore_conf`)."""
from __future__ import annotations

import os
import tempfile
import time as _time
from typing import Optional

from awgbot.common import config
from awgbot.infra import awg as pkg       # имена пакета — через него: их подменяют тесты, и подмена должна видеться везде

from awgbot.core.iface.model import Peer
from awgbot.infra import coreclient, zonexec
from awgbot.proto.errors import RemoteError

from . import iface_zone as zone
from . import seam
from .common import AwgError, refused


# ─────────────────────────────────────────────────────────────────────────────
# Применение конфига (syncconf, без рестарта — не рвёт активных)
# ─────────────────────────────────────────────────────────────────────────────

APPLY_S = 15        # срок применения целиком: strip и syncconf — из одного запаса


def apply_config(iface: Optional[str] = None) -> None:
    """awg syncconf <if> <конфиг без расширений awg-quick> — на живую, без
    перезапуска интерфейса (гостевой экземпляр, программы — исполнителем зоны).
    Вывод `awg-quick strip` — во временный файл; его stderr не читается
    (предупреждение 'world accessible' безвредно).

    Файл кладём РЯДОМ С КОНФИГОМ и с правами 0600 с первого байта, а не в /tmp с
    фиксированным именем. В нём приватный ключ сервера: с обычной маской он был
    бы читаем всеми и ложился бы в общий /tmp на каждое добавление устройства.
    Предсказуемое имя там же открывает подмену симлинком. Каталог AWG_DIR — 700
    и наш. Файл убирается при любом исходе.
    """
    name = pkg.iface_of(iface)
    deadline = _time.monotonic() + APPLY_S
    strip = ["awg-quick", "strip", pkg.conf_path(name)]
    try:
        fd, tmp = tempfile.mkstemp(prefix=".strip.", dir=str(config.AWG_DIR))
    except OSError as e:
        raise AwgError(f"Временный файл конфига не создан в {config.AWG_DIR} ({e.strerror or type(e).__name__})") from None
    try:
        with os.fdopen(fd, "wb") as out:
            done = zonexec.run(strip, timeout=APPLY_S, errors=seam.ZONE)
            if done.returncode != 0:
                raise seam.ZONE.failed(strip, "")         # stderr strip не читается — и в отказе его нет, как прежде
            out.write(done.stdout)
        zonexec.run(["awg", "syncconf", name, tmp], timeout=max(1.0, deadline - _time.monotonic()),
                    check=True, errors=seam.ZONE)
    finally:
        try:
            os.unlink(tmp)
        except OSError:
            pass


def _backup_conf(iface: Optional[str] = None) -> None:
    path = pkg.conf_path(iface)
    pkg.copy_file(path, path + ".bak")


def _restore_conf(iface: Optional[str] = None) -> None:
    path = pkg.conf_path(iface)
    pkg.copy_file(path + ".bak", path)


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
