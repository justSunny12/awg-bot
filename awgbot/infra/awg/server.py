"""server.py — часть пакета awg (см. __init__): статистика пиров, статус
сервиса, каталог для вотчдога, перезапуск сервера."""
from __future__ import annotations

import os
import time as _time
from typing import Optional

from awgbot.common import config
from awgbot.infra import awg as pkg       # имена пакета — через него: их подменяют тесты, и подмена должна видеться везде

from awgbot.infra import coreclient, zonexec
from awgbot.proto.errors import RemoteError

from . import iface_zone as zone
from .common import log, refused
from .quickstrip import strip_quick
from .seam import ZONE

SYS_NET = "/sys/class/net"            # интерфейсы ядра каталогами: наличие — без программы


# ─────────────────────────────────────────────────────────────────────────────
# Статистика
# ─────────────────────────────────────────────────────────────────────────────

def show_dump(iface: Optional[str] = None) -> list[dict]:
    """Пиры интерфейса со слов ядра: рукопожатия и счётчики.

    Единственное место, где интерфейс нужен по существу: счётчики и хендшейки
    живут в ядре по интерфейсам, и опрос одного не увидит пиров другого."""
    if config.GUEST:
        return zone.show_dump(iface)
    name = pkg.iface_of(iface)
    try:
        found = coreclient.iface().show(name)
    except RemoteError as e:
        raise refused(f"состояние интерфейса {name}", e) from None
    return [{"public_key": p.pub, "endpoint": p.endpoint, "allowed_ips": ",".join(p.allowed),
             "address": p.allowed[0].split("/")[0] if p.allowed else None,
             "last_handshake": p.handshake, "rx": p.rx, "tx": p.tx} for p in found]


# ─────────────────────────────────────────────────────────────────────────────
# Статус сервиса / мониторинг
# ─────────────────────────────────────────────────────────────────────────────

def awg_responding() -> bool:
    """Интерфейс отвечает на опрос = AWG жив."""
    if config.GUEST:
        return zone.awg_responding()
    try:
        coreclient.iface().show(config.AWG_INTERFACE)
        return True
    except RemoteError as e:
        if e.name not in ("unavailable", "timeout", "busy") or e.data.get("cmd"):
            return False                          # core на месте, а интерфейс не отвечает
    # core недоступен или занят — это не «сервер AWG лежит»: есть ли интерфейс, смотрим сами
    # (каталог ядра, без программы), чтобы не поднимать ложную тревогу о простое при работающем VPN
    log.warning("состояние AWG: core недоступен — проверяю интерфейс напрямую")
    return os.path.exists(f"{pkg.SYS_NET}/{config.AWG_INTERFACE}")


# ─────────────────────────────────────────────────────────────────────────────
# То же самое без оглядки на способ запуска
# ─────────────────────────────────────────────────────────────────────────────

def watch_root() -> Optional[str]:
    """Каталог с файлами awg — для inotify: AWG_DIR хоста."""
    return config.AWG_DIR


def _boot_time_iso() -> Optional[str]:
    """Время загрузки системы — ISO в UTC с суффиксом Z."""
    try:
        with open("/proc/stat", "r", encoding="ascii", errors="replace") as fh:
            for line in fh:
                if line.startswith("btime "):
                    ts = int(line.split()[1])
                    return _time.strftime("%Y-%m-%dT%H:%M:%SZ", _time.gmtime(ts))
    except (OSError, ValueError, IndexError):
        return None
    return None


def service_started_at() -> Optional[str]:
    """Когда стартовало то, что держит наши правила iptables: время загрузки
    системы — наши цепочки живут в таблицах хоста и переживают всё, кроме
    перезагрузки: ни `awg-quick down/up`, ни рестарт бота их не трогают.
    Смысл метки: «состояние, которое мы поддерживаем, обнулилось — переналожи».
    Момент подъёма интерфейса не годится: он меняется чаще, чем состояние
    теряется, и гонял бы реконсиляцию впустую.
    """
    return pkg._boot_time_iso()


def restart_server() -> None:
    """Перезапуск AmneziaWG: awg-quick down/up. Правила iptables при этом не
    слетают, но реконсиляция блокировок в вызывающем безвредна.

    В гостевом режиме (гость) интерфейс — клон в сетевом
    пространстве зоны без awg-quick: конфиг клона без хуков и Table, адрес и
    маршрут клону ставила зона; перезапуск — вниз, setconf, вверх."""
    if config.GUEST:
        iface = config.AWG_INTERFACE
        # гость уже внутри зоны (NetworkNamespacePath), скрипт зоны ему не нужен и недоступен
        # (ip netns exec — CAP_SYS_ADMIN); setconf не знает расширений awg-quick — файл без них
        # собирается из ТЕКУЩЕГО .conf (пиры за время обслуживания) тем же срезом, что у syncconf
        # (`quickstrip`: Address, MTU, DNS, Table, хуки и SaveConfig в [Interface], без учёта регистра)
        setconf = config.CONF_PATH[:-5] + ".setconf" if config.CONF_PATH.endswith(".conf") else config.CONF_PATH + ".setconf"
        try:
            with open(config.CONF_PATH, encoding="utf-8") as f:
                text = f.read()
            pkg.write_file(setconf, strip_quick(text))   # всегда из текущего .conf: пиры за время обслуживания
        except OSError:
            setconf = config.CONF_PATH
        zonexec.run(["ip", "link", "set", iface, "down"], timeout=30, errors=ZONE)
        zonexec.run(["awg", "setconf", iface, setconf], timeout=60, check=True, errors=ZONE)
        zonexec.run(["ip", "link", "set", iface, "up"], timeout=30, check=True, errors=ZONE)
        return
    try:
        coreclient.iface().restart(config.AWG_INTERFACE)
    except RemoteError as e:
        raise refused(f"перезапуск {config.AWG_INTERFACE}", e) from None
