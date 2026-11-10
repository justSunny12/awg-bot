"""apply.py — часть пакета nftguard (см. __init__): таблица хоста через core.

Таблицу `inet awg_bot_guard` собирает, ставит и возвращает тактом core
(`awgbot/core/fw/host`): он проверяет текст, пишет файл загрузки, закрепляет
его загрузку при старте системы и держит срок пробной постановки. Отсюда
уходит спецификация (`tocore.to_host`) и сюда приходит ответ; отказ core —
`GuardError`. Файл таблицы этот слой только читает: строки-комментарии с
адресами имён вайтлиста и сверка «файл = желаемому» для экрана.
"""
from __future__ import annotations

import os
import subprocess
from pathlib import Path
from typing import Callable, Optional, TypeVar

from awgbot.common import config
from awgbot.core.fw.model import TRY_MAX, TRY_MIN
from awgbot.infra import coreclient, systemd
from awgbot.infra import nftguard as pkg       # имена пакета — через него: их подменяют тесты
from awgbot.infra.nftguard.common import log
from awgbot.proto.errors import RemoteError

T = TypeVar("T")

# Гостевой экземпляр к core хоста не ходит: файервол хоста ведёт бот хоста. Команды
# отказывают, чтения отвечают «ничего нет» — раньше обращения к core, в каждой функции.
GUEST_REFUSED = "гостевой экземпляр файерволом хоста не управляет"


# Отказы core — словами: до человека (чат, терминал) имена его кодов не доходят.
_WHY = {
    ("unavailable", None): "служба хоста не отвечает",
    ("busy", None): "служба хоста занята",
    ("invalid", "no_accepted"): "принятой таблицы ещё нет — её ставит бот при запуске",
    ("invalid", "range"): f"срок проверки — от {TRY_MIN} до {TRY_MAX} секунд",
    ("invalid", "shape"): "значение настроек файервола не по форме (подробности — в журнале awg-core)",
    ("invalid", "unknown"): "такого набора в таблице нет",
}


def _core(what: str, call: Callable[[], T]) -> T:
    """Вызов core; отказ — `GuardError` словами: что не вышло и почему."""
    try:
        return call()
    except RemoteError as e:
        data = getattr(e, "data", {}) or {}
        why, cmd, tail = data.get("why"), data.get("cmd"), data.get("tail")
        said = _WHY.get((e.name, why)) or _WHY.get((e.name, None))
        if said:
            text = f"{what}: {said}"
        else:
            text = f"{what}: служба хоста отказала ({e.name}{', ' + str(why) if why else ''})"
        if cmd:
            text += f" — {cmd}" + (f": {tail}" if tail else "")
        raise pkg.GuardError(text) from None
    except ValueError as e:                        # аргумент не по договору — до core не дошёл
        raise pkg.GuardError(f"{what}: {e}") from None


# ── файл таблицы: только чтение ──────────────────────────────────────────────

def read_file() -> str:
    try:
        return Path(pkg.RULES_FILE).read_text(encoding="utf-8")
    except OSError:
        return ""


# ── принятая таблица ─────────────────────────────────────────────────────────

def apply(spec: pkg.GuardSpec) -> bool:
    """Таблица — принятая: в ядро и в файл загрузки. True — она изменилась
    (та же — core хост не трогает). Шла проба — такая постановка её снимает."""
    if config.GUEST:
        raise pkg.GuardError(GUEST_REFUSED)
    put = _core("таблица файервола", lambda: coreclient.fw().host_put(pkg.to_host(spec)))
    if put.try_ended:
        log.warning("файервол: проверка входа прервана — принятая таблица сменилась")
    return bool(put.changed)


def reconcile(admin_ips, channel_extra=(), transit_links=()) -> str:
    """Привести таблицу к желаемой: 'ok' (та же) | 'applied' (изменилась) | 'nat'
    (изменилась, фильтр выключен — форма только с NAT). Расхождение ядра или
    файла с принятой (таблицу снесли, набор правили руками) чинит сам core,
    тактом."""
    spec = pkg.build_spec(admin_ips if pkg.enabled() else [], channel_extra, transit_links)
    if not pkg.apply(spec):
        return "ok"
    return "applied" if spec.filter else "nat"


def remove(transit_links=()) -> list[str]:
    """Снять фильтр; вход снаружи становится открыт всем (доступ не теряется).
    Таблица остаётся в форме только с NAT: без маскарада пользователи потеряли
    бы интернет — «выключить файервол» этого не обещает."""
    done: list[str] = []
    spec = pkg.build_spec([], transit_links=transit_links, filter=False)
    try:
        pkg.apply(spec)
        done.append("фильтр снят, выход пользователей в интернет (NAT) оставлен")
    except pkg.GuardError as e:
        done.append(f"NAT-only форма не применена: {e}")
    return done


# ── пробная таблица ──────────────────────────────────────────────────────────

def try_apply(spec: pkg.GuardSpec, seconds: int) -> None:
    """Пробная таблица: только в ядро, на срок; по сроку core сам вернёт
    принятую. Продлить пробу нельзя."""
    if config.GUEST:
        raise pkg.GuardError(GUEST_REFUSED)
    _core("пробная таблица файервола", lambda: coreclient.fw().host_try(pkg.to_host(spec), int(seconds)))


def try_end() -> bool:
    """Снять пробу сейчас: в ядре — принятая. False — пробы не было."""
    if config.GUEST:
        raise pkg.GuardError(GUEST_REFUSED)
    return bool(_core("снятие пробы файервола", lambda: coreclient.fw().host_try_end()))


def accepted() -> bool:
    """Есть ли у core принятая таблица (без неё пробу не начать: возвращаться не к чему)."""
    if config.GUEST:
        return False
    return bool(_core("состояние файервола", lambda: coreclient.fw().host_state()).accepted)


def try_left() -> int:
    """Сколько секунд осталось пробе; 0 — пробы нет."""
    if config.GUEST:
        return 0
    return int(_core("состояние файервола", lambda: coreclient.fw().host_state()).try_left)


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

def ufw_active() -> bool:
    try:
        out = subprocess.run(["ufw", "status"], capture_output=True, timeout=10,
                             env={**os.environ, "LC_ALL": "C"}).stdout        # «Status: active» без перевода
    except (OSError, subprocess.SubprocessError):
        return False
    return b"Status: active" in out


def firewalld_active() -> bool:
    """Второй владелец правил на RHEL-семействе; на apt-системах редко, но
    ставится руками."""
    return systemd.is_active("firewalld") is True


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
