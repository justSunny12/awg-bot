"""admin.py — слова главной администратора: заголовок с хостом, состоянием AWG и временем работы, замер ресурсов, три
раскрываемых блока — доступ через шлюзы, профили, свои устройства, — под ними трафик месяца, обновление и переезд,
последней строкой — когда снят замер; подписи кнопок главной и всплывашка «Обновляю…».

Что показать, решает обработчик по ответам агента; здесь — только слова и их склейка. Слова-кнопки и ряды приходят
готовыми. Заголовок блока — простой текст: кнопки в нём телефон не рисует. Имена экранируются здесь.
"""
from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Final, Literal

from awgbot.proto.types import Moment
from awgbot.render import links
from awgbot.render.clock import Clock
from awgbot.render.devices.terms import EMPTY as NO_DEVICES
from awgbot.render.gateways import terms as gw_words
from awgbot.render.gateways.terms import name as gateway_name
from awgbot.render.migration import gateways_tail
from awgbot.render.overview import month
from awgbot.render.panel.client import RF_NAME
from awgbot.render.textfmt import rich
from awgbot.render.textfmt.base import _e
from awgbot.render.timeutil import brief_units, fmt_remaining_short
from awgbot.render.units import disk_lines, online_value, pair, plural_ru, volume
from awgbot.render.words import ver

# ── подписи кнопок главной ──────────────────────────────────────────────────
MY_DEVICES: Final = "📱 Мои устройства"
MY_RF: Final = f"🇷🇺 Мой {RF_NAME}"
PROFILES: Final = "👥 Профили"
ADD_PROFILE: Final = "➕ Профиль"
ALL_PROFILES: Final = "Все профили"
ALL_DEVICES: Final = "Все устройства"
BROADCAST: Final = "📢 Объявление"
GATEWAYS: Final = "🛰 Шлюзы"
SETTINGS: Final = "⚙️ Настройки"
WHO_HAS_RF: Final = "👥 Кому доступен"
RF_PARAMS: Final = "⚙️ Параметры"
EXTEND: Final = "продлить"
SWITCH: Final = "переключить"
UPDATE: Final = "обновить"
LINK: Final = "ссылка"
QR: Final = "QR"
FILE: Final = "файл"

REFRESHING: Final = "Обновляю…"          # всплывашка «🔄 Обновить» прежних сообщений
HOST_UNKNOWN: Final = "AWG"              # имя хоста не узнать
RF_ROW: Final = f"🇷🇺 {RF_NAME}"

# доступ через шлюзы глазами администратора: broken — самопроверка обвязки не прошла; пусто — строки нет
Rf = Literal["", "up", "down", "broken"]
Reserve = Literal["alive", "silent", "checking"]   # резервный шлюз по замерам: жив / не отвечает / серии ещё нет


@dataclass(frozen=True)
class Metrics:
    """Замер ресурсов для строки «📈»: загрузка процессора и памяти в процентах, память в байтах (занято, всего) и
    носители [(занято, всего)]; `None` — данных нет."""
    cpu: float | None
    ram: float | None
    ram_used: int | None
    ram_total: int | None
    disks: list[tuple[int, int]]


@dataclass(frozen=True)
class Gw:
    """Шлюз доступа: номер слота (дверь в его карточку), имя устройства и подпись места (пусто — нет); имя пусто —
    слот не назван в перечне. `ping` — ответ шлюза, мс (`None` — не измерен); `bad_for` — сколько секунд не
    отвечает."""
    slot: int
    name: str = ""
    label: str = ""
    ping: int | None = None
    bad_for: int = 0


@dataclass(frozen=True)
class Gateways:
    """Шлюзы доступа глазами администратора: несущий трафик (`None` — никто) и резервные в порядке замеров."""
    active: Gw | None
    standby: list[tuple[Gw, Reserve]]


@dataclass(frozen=True)
class Soon:
    """Профиль, чья подписка истекает: значок состояния, номер, имя, конец."""
    icon: str
    profile: int
    name: str
    end: Moment


@dataclass(frozen=True)
class Traffic:
    """Трафик месяца по серверу и через шлюзы; `rf_on` — доступ через шлюзы развёрнут и включён; `rf_fault` — учёт
    не идёт."""
    month: int
    rf: int
    rf_on: bool
    rf_fault: bool


@dataclass(frozen=True)
class Tail:
    """Временные строки: доступная версия, ход набора обновлений (тег, шаг, всего), ход переезда (профили,
    устройства людей и устройства шлюзов: готово, всего)."""
    available: str = ""
    run: tuple[str, int, int] | None = None
    migration: tuple[int, int, int, int, int, int] | None = None


# ── заголовок и замер ───────────────────────────────────────────────────────
def host_head(host: str | None, alive: bool | None, uptime: int | None) -> str:
    """Хост и состояние AWG; не мерили — «…»."""
    if alive is None:
        state = "…"
    elif not alive:
        state = "🔴 AWG не отвечает"
    else:
        state = "🟢 работает" + (f" · {brief_units(fmt_remaining_short(uptime))}" if uptime else "")
    return rich.head(f"🛠 <b>{_e(host or HOST_UNKNOWN)}</b> {state}")


def _pct(v: float | None) -> str:
    return f"{v:.0f}%" if v is not None else "?"


def metrics_para(m: Metrics | None) -> str:
    """«📈 CPU 12% · RAM 3,13/7,63 ГБ · диск 10/200 ГБ»; носителей несколько — своими строками."""
    if m is None:
        return rich.para("📈 Метрики: ещё нет замера")
    ram = pair(m.ram_used, m.ram_total) if m.ram_used is not None and m.ram_total else _pct(m.ram)
    line = f"📈 CPU {_pct(m.cpu)} · RAM {ram}"
    disks = [x.strip() for x in disk_lines(m.disks)]
    return rich.para(f"{line} · {disks[0]}") if len(m.disks) == 1 else rich.para(line, *disks)


# ── доступ через шлюзы ──────────────────────────────────────────────────────
def _gw_name(g: Gw) -> str:
    return gateway_name(g.slot, g.name, g.label)


def rf_state(rf: Rf, gateways: Gateways) -> str:
    """Состояние доступа в заголовке блока. Обвязка не встала — так и сказано, без шлюзов: само это не пройдёт, и дело не
    в них. Не отвечающий резерв красит работающий доступ в 🟡."""
    if rf == "broken":
        return "🔴 не удалось развернуть"
    active, standby = gateways.active, [st for _g, st in gateways.standby]
    if rf == "up":
        spare = {"alive": "жив", "silent": "не отвечает", "checking": "проверяется"}
        said = ["🟡 работает" if "silent" in standby else "🟢 работает"]
        if active is not None:
            said.append(_e(_gw_name(active)))
        if standby:
            said.append(f"резерв {spare[standby[0]]}")
        return " · ".join(said)
    silent = ([active] if active is not None else []) + [g for g, st in gateways.standby if st == "silent"]
    if len(silent) > 1:
        return "🔴 недоступен · не отвечают " + ("оба шлюза" if len(silent) == 2 else f"шлюзы ({len(silent)})")
    if not silent:
        return "🔴 недоступен"
    return f"🔴 недоступен · {_e(_gw_name(silent[0]))} не отвечает" + (", резерв жив" if "alive" in standby else "")


def _door(g: Gw) -> str:
    return rich.go(links.param(links.GW, g.slot), _gw_name(g))


def _ping(g: Gw) -> str:
    return gw_words.ping(g.ping)


def _silent(g: Gw) -> str:
    return gw_words.silent(g.bad_for)


def gateway_facts(rf: Rf, gateways: Gateways, switch: str) -> list[tuple[str, str]]:
    """Шлюзы строками, имя — дверь в карточку. `switch` — слово-кнопка «переключить» на резерв: следующий шаг, когда
    несущий лежит, а резерв жив."""
    active = gateways.active
    rows = []
    if active is not None:
        rows.append((_door(active), f"🟢 {gw_words.ACTIVE}{_ping(active)}" if rf == "up"
                     else f"🔴 {gw_words.ACTIVE}, {_silent(active)}"))
    for g, st in gateways.standby:
        said = {"alive": f"🟢 {gw_words.STANDBY}{_ping(g)}", "checking": f"🟡 {gw_words.STANDBY}, {gw_words.CHECKING}",
                "silent": f"🔴 {gw_words.STANDBY}, {_silent(g)}"}[st]
        rows.append((_door(g), f"{said} · {switch}" if switch and st == "alive" else said))
    return rows


def rf_fold(rf: Rf, gateways: Gateways, switch: str, *rows: str) -> str:
    """Блок доступа через шлюзы; его администратор не видит — пусто."""
    if not rf:
        return ""
    return rich.fold(f"{RF_ROW} · {rf_state(rf, gateways)}",
                     rich.facts([] if rf == "broken" else gateway_facts(rf, gateways, switch)), *rows)


# ── профили ─────────────────────────────────────────────────────────────────
def profiles_fold(clock: Clock, *, online: tuple[int, int], expiring: int, unassigned: int,
                  soon: Iterable[tuple[Soon, str]], actions: str) -> str:
    """Блок профилей: на связи (`online` — профилей, устройств), без владельца, истекают и сами истекающие — имя,
    когда, слово-кнопка «продлить». Нулевой счётчик — без двери: за ней пустой экран."""
    title = f"{PROFILES} · онлайн {online[0]}" + (f" · 🟡 истекают {expiring}" if expiring else "") \
        + (f" · без владельца {unassigned}" if unassigned else "")
    value = online_value(*online)
    rows = [("📶 Онлайн", rich.go(links.ONLINE, value) if online[1] else value)]
    if unassigned:
        word = plural_ru(unassigned, "устройство", "устройства", "устройств")
        rows.append(("📦 Без владельца", rich.go(links.UNASSIGNED, f"{unassigned} {word}")))
    if expiring:
        rows.append(("🟡 Истекают", rich.go(links.EXPIRING, str(expiring))))
    rows += [(f"{rich.NEST}{p.icon} {rich.go(links.param(links.CL, p.profile), p.name)}",
              f"{clock.tg_r(p.end)} · {extend}") for p, extend in soon]
    return rich.fold(title, rich.facts(rows), actions)


# ── свои устройства ─────────────────────────────────────────────────────────
def mine_fold(total: int, devices: Iterable[tuple[int, str, Sequence[str]]], actions: str, *,
              adding: bool = False) -> str:
    """Блок своих устройств: `total` — всего, `devices` — (номер, имя, слова-кнопки выдачи) тех, кому настройки
    выдаются. Устройств нет — строка с тем, что делать; `adding` — имя первого уже вводят, кнопки в блоке нет, и на неё
    строка не указывает."""
    rows = [(rich.go(links.param(links.DEV, n), name), " · ".join(ways)) for n, name, ways in devices]
    none = "" if total else rich.para(NO_DEVICES if adding else f"{NO_DEVICES} — добавь первое кнопкой ниже")
    return rich.fold(f"{MY_DEVICES} · {total}", none, rich.facts(rows), actions)


# ── трафик, обновление, переезд ─────────────────────────────────────────────
def traffic_facts(clock: Clock, t: Traffic) -> list[tuple[str, str]]:
    """Трафик месяца — дверью; строка через шлюзы — при включённом доступе и при трафике месяца, хотя бы доступ уже
    выключили; сбой учёта — хвостом без слов ядра."""
    rows = [(f"📊 Трафик за {month.label(clock)}",
             rich.go(links.TRAFFIC, volume(t.month)) if t.month else volume(t.month))]
    if t.rf or t.rf_on:
        rows.append((f"└ {RF_ROW}", volume(t.rf) + (" · ⚠️ учёт не идёт" if t.rf_fault else "")))
    return rows


def migration_counts(p: tuple[int, int, int, int, int, int]) -> str:
    """«1 из 2 профилей · 1 из 2 устройств · 🛰 0 из 1» — ход переезда: люди и их устройства, шлюзы — хвостом (их
    устройства — не устройства людей, но готовность ждёт и их). Шлюзов в составе нет — хвоста нет; людей нет — нет
    и их чисел (нули не выводим)."""
    pd, pt, dd, dt, gd, gt = p
    parts = []
    if pt:
        parts += [_of_profiles(pd, pt),
                  f"{dd} из {dt} {plural_ru(dt, 'устройства', 'устройств', 'устройств')}"]
    if gt:
        parts.append(gateways_tail(gd, gt))
    return " · ".join(parts)


def _of_profiles(done: int, total: int) -> str:
    return f"{done} из {total} {plural_ru(total, 'профиля', 'профилей', 'профилей')}"


def migration_facts(p: tuple[int, int, int, int, int, int] | None) -> list[tuple[str, str]]:
    """«🚚 Переезд | 11 из 12 профилей» дверью в обзор, где и устройства, и шлюзы. Людей в составе нет — ход шлюзов;
    пустой состав — строки нет."""
    if p is None or (p[1] == 0 and p[5] == 0):
        return []
    return [("🚚 Переезд", rich.go(links.MIGRATION, _of_profiles(p[0], p[1]) if p[1] else migration_counts(p)))]


def tail_facts(t: Tail, update: str) -> list[tuple[str, str]]:
    """Временные строки: ход набора — дверью в обновления, иначе доступная версия — дверью в её список изменений со
    словом-кнопкой `update`; переезд."""
    rows = []
    if t.run is not None:
        tag, n, total = t.run
        rows.append((f"🟡 Обновление до {_e(ver(tag))}", rich.go(links.UPD, f"{n} из {total}")))
    elif t.available:
        rows.append((f"⬆️ Доступна {rich.go(links.CHANGES, ver(t.available))}", update))
    return rows + migration_facts(t.migration)


def refreshed(clock: Clock, at: Moment | None) -> str:
    """«обновлено 2 минуты назад 🔄» — живым временем, 🔄 — перечитать; замера нет — «сейчас»."""
    return rich.para(f"обновлено {clock.tg_r(clock.after(0) if at is None else at)} {rich.go(links.REFRESH, '🔄')}")


__all__ = ["ADD_PROFILE", "ALL_DEVICES", "ALL_PROFILES", "BROADCAST", "EXTEND", "FILE", "GATEWAYS", "Gateways", "Gw",
           "HOST_UNKNOWN", "LINK", "MY_DEVICES", "MY_RF", "Metrics", "PROFILES", "QR", "REFRESHING", "RF_PARAMS",
           "RF_ROW", "Reserve", "Rf", "SETTINGS", "SWITCH", "Soon", "Tail", "Traffic", "UPDATE", "WHO_HAS_RF",
           "gateway_facts", "host_head", "metrics_para", "migration_counts", "migration_facts", "mine_fold",
           "profiles_fold", "refreshed", "rf_fold", "rf_state", "tail_facts", "traffic_facts"]
