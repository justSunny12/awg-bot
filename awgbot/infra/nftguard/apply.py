"""apply.py — часть пакета nftguard (см. __init__): таблица хоста через core.

Таблицу `inet awg_bot_guard` собирает, ставит и возвращает тактом core
(`awgbot/core/fw/host`): он проверяет текст, пишет файл загрузки, закрепляет
его загрузку при старте системы и держит срок пробной постановки. Отсюда
приходят ответы на чтения; отказ core — `GuardError`. Ставит таблицу (принятую
и пробную) модуль файервола агента — здесь только чтения. Файл таблицы этот
слой только читает: строки-комментарии с адресами имён вайтлиста и сверка
«файл = желаемому» для экрана.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Callable, Optional, TypeVar

from awgbot.common import config
from awgbot.infra import coreclient
from awgbot.infra import nftguard as pkg       # имена пакета — через него: их подменяют тесты
from awgbot.infra.nftguard.common import log
from awgbot.proto.errors import RemoteError

T = TypeVar("T")

# Гостевой экземпляр к core хоста не ходит: файервол хоста ведёт бот хоста. Команды
# отказывают, чтения отвечают «ничего нет» — раньше обращения к core, в каждой функции.
GUEST_REFUSED = "гостевой экземпляр файерволом хоста не управляет"


def _core(what: str, call: Callable[[], T]) -> T:
    """Вызов core; отказ — `GuardError` словами: что не вышло и почему (слова —
    одни для всего файервола, `domain.notices.firewall.core_refusal`)."""
    from awgbot.domain.notices.firewall import ARGUMENT, core_refusal
    try:
        return call()
    except RemoteError as e:
        data = getattr(e, "data", {}) or {}
        why, cmd, tail = data.get("why"), data.get("cmd"), data.get("tail")
        detail = (str(cmd) + (f": {tail}" if tail else "")) if cmd else ""
        raise pkg.GuardError(core_refusal(what, e.name, str(why or ""), detail)) from None
    except ValueError as e:                        # аргумент не по договору — до core не дошёл
        raise pkg.GuardError(core_refusal(what, "invalid", ARGUMENT, str(e))) from None


# ── файл таблицы: только чтение ──────────────────────────────────────────────

def read_file() -> str:
    try:
        return Path(pkg.RULES_FILE).read_text(encoding="utf-8")
    except OSError:
        return ""


# ── что стоит в ядре ─────────────────────────────────────────────────────────

def table_present() -> bool:
    if config.GUEST:
        return False
    return bool(_core("состояние файервола", lambda: coreclient.fw().host_state()).table)


def nat_covers(subnet: str) -> bool:
    """Живая таблица маскарадит эту подсеть? Проверка для доктора условной
    маршрутизации: NAT держит эта таблица, и «нет правила iptables» не значит
    «пользователи не выйдут наружу»."""
    if config.GUEST:
        return False
    # отказ core поднимается (`GuardError`): «не узнать» — не «NAT нет»
    if not _core("состояние файервола", lambda: coreclient.fw().host_state()).nat:
        return False
    live = pkg.live_set(pkg.SET_TUNNEL_NETS)
    return live is not None and subnet in live


def live_set(name: str) -> Optional[set[str]]:
    """Элементы набора из ядра; None — таблицы или набора нет."""
    if config.GUEST:
        return None
    got = _core(f"набор {name}", lambda: coreclient.fw().host_set(name))
    return set(got.elems) if got.present else None


def live_set_counters(name: str) -> dict[str, int]:
    """Элементы динамического набора со счётчиками: адрес → пакеты; нет набора — пусто."""
    if config.GUEST:
        return {}
    return {c.addr: int(c.packets) for c in _core(f"набор {name}", lambda: coreclient.fw().host_counters(name))}


def relay_packets() -> Optional[int]:
    """Пакеты, прошедшие через правило пересылки хвоста; None — правила нет."""
    if config.GUEST:
        return None
    got = _core("пересылка хвоста", lambda: coreclient.fw().host_relay())
    return int(got.packets) if got.present else None


# ── другие владельцы правил на хосте ─────────────────────────────────────────

_UFW_ENABLED = re.compile(r"""^[ \t]*ENABLED[ \t]*=[ \t]*["']?([A-Za-z]+)""", re.M)
_ALIVE = ("active", "reloading")         # что `systemctl is-active` считает живым


def ufw_active() -> bool:
    """Включён ли ufw — по его настройке (`ENABLED=yes` в `ufw.conf`: её пишут
    `ufw enable`/`ufw disable`, и по ней он грузит правила при старте
    системы), без запуска программы. Файла нет — ufw не установлен; файл не
    читается — не узнать, и это, как прежде при отказе программы, «не
    активен»: о втором владельце правил только предупреждают, действий по
    этому ответу никто не делает."""
    try:
        text = Path(pkg.UFW_CONF).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False
    found = _UFW_ENABLED.findall(text)                 # файл читает sh: действует последнее присваивание
    return bool(found) and found[-1].lower() == "yes"


def firewalld_active() -> bool:
    """Второй владелец правил на RHEL-семействе; на apt-системах редко, но
    ставится руками. Состояние юнита — у службы хоста (`unit.state`); она не
    ответила или systemd промолчал — не узнать, и это, как прежде, «не
    активен» (только предупреждение на экране и при старте). Гостевой
    экземпляр службу хоста не спрашивает: файервол хоста резерва — не его."""
    if config.GUEST:
        return False
    try:
        st = coreclient.unit().state("firewalld.service")
    except (RemoteError, ValueError) as e:
        log.debug("состояние firewalld не узнано: %s", e)
        return False
    return st.active in _ALIVE


def status(admin_ips, transit_links=()) -> dict:
    if config.GUEST:
        raise pkg.GuardError(GUEST_REFUSED)
    spec = pkg.build_spec(admin_ips, transit_links=transit_links)
    text = pkg.render(spec)
    st = _core("состояние файервола", lambda: coreclient.fw().host_state())
    present = bool(st.table)
    return {
        "enabled": pkg.enabled(), "present": present, "file": pkg.read_file() == text,
        "live_admin": pkg.live_set(pkg.SET_TUNNEL_ADMIN) if present else None,
        "live_allow4": pkg.live_set(pkg.SET_ALLOW4) if present else None,
        "spec": spec, "trial": int(st.try_left), "ufw": pkg.ufw_active(),
        "firewalld": pkg.firewalld_active(),
    }
