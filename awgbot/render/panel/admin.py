"""admin.py — слова главной администратора: шапка хоста с состоянием AWG и временем работы, замер ресурсов,
доступ через шлюзы, счётчики «на связи», «истекают», «без профиля», трафик месяца со строкой через шлюзы,
обновление и переезд, строка свежести; подписи кнопок главной и всплывашка «Обновляю…».

Что показать, решает обработчик по ответам агента; здесь — только слова и склейка тем же текстом, что видел
человек. Пустые строки — разделители блоков: пустой блок не оставляет двух пустых строк подряд.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Final, Literal

from awgbot.proto.types import Moment
from awgbot.render import links
from awgbot.render import moment as _m
from awgbot.render.clock import Clock
from awgbot.render.panel.client import RF_NAME
from awgbot.render.screen import head
from awgbot.render.textfmt.base import _e, deep_link, rf_value, sub_line
from awgbot.render.timeutil.fmt import brief_units, fmt_remaining_short
from awgbot.render.units import disk_lines, online_value, plural_ru, ram_pair, volume
from awgbot.render.updates import release_url

# ── подписи кнопок главной ──────────────────────────────────────────────────
MY_DEVICES: Final = "📱 Мои устройства"
MY_RF: Final = f"🇷🇺 Мой {RF_NAME}"
PROFILES: Final = "👥 Профили"
ADD_PROFILE: Final = "➕ Профиль"
BROADCAST: Final = "📢 Объявление"
GATEWAYS: Final = "🛰 Шлюзы"
SETTINGS: Final = "⚙️ Настройки"

REFRESHING: Final = "Обновляю…"          # всплывашка «🔄 Обновить» прежних сообщений
HOST_UNKNOWN: Final = "AWG"              # имя хоста не узнать

_MONTHS: Final = ("январь", "февраль", "март", "апрель", "май", "июнь", "июль", "август", "сентябрь", "октябрь",
                  "ноябрь", "декабрь")

Rf = Literal["", "up", "down"]           # доступ через шлюзы глазами администратора; пусто — строки нет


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
class Traffic:
    """Трафик месяца по серверу и через шлюзы; `rf_shown` — строку через шлюзы показывать; `rf_fault` — учёт не
    идёт."""
    month: int
    rf: int
    rf_shown: bool
    rf_fault: bool


@dataclass(frozen=True)
class Tail:
    """Временные строки: доступная версия, ход набора обновлений (тег, шаг, всего), ход переезда (профили и
    устройства: готово, всего)."""
    available: str = ""
    run: tuple[str, int, int] | None = None
    migration: tuple[int, int, int, int] | None = None


def month_label(clock: Clock) -> str:
    """«сентябрь» — текущий месяц пояса показа в заголовке трафика; год не пишется: месяц всегда текущий."""
    return _MONTHS[clock.now.astimezone(clock.tz).month - 1]


def _status(alive: bool | None, uptime: int | None) -> str:
    if alive is None:
        return "…"
    if not alive:
        return "🔴 AWG не отвечает"
    return "🟢 работает" + (f" · {brief_units(fmt_remaining_short(uptime))}" if uptime else "")


def _pct(v: float | None) -> str:
    return f"{v:.0f}%" if v is not None else "?"


def metrics_lines(m: Metrics | None) -> list[str]:
    """«📈 CPU 12% · RAM 3 200/7 812 МБ» и строки носителей; замера нет — «ещё нет замера»."""
    if m is None:
        return ["📈 Метрики: ещё нет замера"]
    ram = ram_pair(m.ram_used, m.ram_total) if m.ram_used is not None and m.ram_total else _pct(m.ram)
    return [f"📈 CPU {_pct(m.cpu)} · RAM {ram}", *disk_lines(m.disks)]


def rf_status_line(rf: Rf) -> str:
    """Доступ через шлюзы в блоке состояния: работает или нет; пусто — строки нет."""
    if not rf:
        return ""
    return f"🇷🇺 {RF_NAME}: 🟢 работает" if rf == "up" else f"🇷🇺 {RF_NAME}: 🔴 временно недоступен"


def rf_traffic_line(t: Traffic) -> str:
    """Вложенная строка трафика через шлюзы под трафиком месяца — простым текстом; сбой учёта — хвостом без слов
    ядра."""
    line = sub_line(f"🇷🇺 {RF_NAME}: {rf_value(t.rf, 0, arrows=False)}")
    return line + (" · ⚠️ учёт трафика РФ-доступа не идёт" if t.rf_fault else "")


def migration_counts(p: tuple[int, int, int, int]) -> str:
    """«1 из 2 профилей · 1 из 2 устройств» — ход переезда."""
    pd, pt, dd, dt = p
    return (f"{pd} из {pt} {plural_ru(pt, 'профиля', 'профилей', 'профилей')} · "
            f"{dd} из {dt} {plural_ru(dt, 'устройства', 'устройств', 'устройств')}")


def migration_line(p: tuple[int, int, int, int] | None, username: str) -> str:
    """«🚚 Переезд: 11 из 12 профилей · 18 из 20 устройств» — пока идёт переезд; «🚚 Переезд» — ссылка на обзор."""
    if p is None or p[1] == 0:
        return ""
    return f"{deep_link(username, links.MIGRATION, '🚚 Переезд')}: {migration_counts(p)}"


def _tail(t: Tail, username: str) -> list[str]:
    out = []
    if t.run is not None:
        tag, n, total = t.run
        tag = tag if tag.startswith("v") else f"v{tag}"
        out.append(deep_link(username, links.UPD, f"🟡 Обновление до {tag}: {n} из {total}"))
    elif t.available:
        tag = t.available if t.available.startswith("v") else f"v{t.available}"
        out.append("<b>" + deep_link(username, links.UPD, f"⬆️ Доступна {tag}") + "</b> — "
                   + f'<a href="{release_url(tag)}">список изменений</a>')
    mig = migration_line(t.migration, username)
    if mig:
        out.append(mig)
    return out


def refreshed_line(clock: Clock, username: str, at: Moment | None) -> str:
    """«<i>обновлено 15.09 12:00:00 (UTC+5) 🔄</i>» — момент замера ссылкой «перечитать»; замера нет — «сейчас»."""
    when = clock.now if at is None else _m.parse_iso(at, clock.tz)
    stamp = f"{_m.fmt_date_ui(when, clock.tz, clock.now)} {_m.fmt_clock_ui(when, clock.tz, seconds=True)}"
    return f"<i>обновлено {deep_link(username, links.REFRESH, stamp + ' 🔄')}</i>"


def _counter(username: str, payload: str, label: str, value: str, n: int) -> str:
    # ссылка — на значении; нулевой счётчик — без ссылки: за ней пустой экран
    return f"{label}: " + (deep_link(username, payload, value) if n else _e(value))


def main_text(clock: Clock, username: str, *, host: str | None, alive: bool | None, uptime: int | None,
              metrics: Metrics | None, rf: Rf, online: tuple[int, int], expiring: int, unassigned: int,
              traffic: Traffic, tail: Tail, at: Moment | None) -> str:
    """Главная: хост и состояние AWG; метрики; доступ через шлюзы, счётчики и трафик (ссылки — на значениях);
    временные строки отдельным блоком; свежесть последней строкой. `online` — (профилей, устройств)."""
    lines = [head(f"🛠 {_e(host or HOST_UNKNOWN)}", _status(alive, uptime)), "", *metrics_lines(metrics), ""]
    status = rf_status_line(rf)
    if status:
        lines.append(status)
    counters = [_counter(username, links.ONLINE, "📶 Онлайн", online_value(*online), online[1])]
    if expiring:
        counters.append(_counter(username, links.EXPIRING, "🟡 Истекают", str(expiring), expiring))
    if unassigned:
        counters.append(_counter(username, links.UNASSIGNED, "📦 Без профиля", str(unassigned), unassigned))
    lines.append(" · ".join(counters))
    lines.append(_counter(username, links.TRAFFIC, f"📊 Трафик за {month_label(clock)}", volume(traffic.month),
                          traffic.month))
    if traffic.rf_shown:
        lines.append(rf_traffic_line(traffic))
    more = _tail(tail, username)
    if more:
        lines += ["", *more]
    lines += ["", refreshed_line(clock, username, at)]
    out: list[str] = []
    for ln in lines:                                   # пустой блок не оставляет двух пустых строк подряд
        if not (ln == "" and out and out[-1] == ""):
            out.append(ln)
    return "\n".join(out)


__all__ = ["ADD_PROFILE", "BROADCAST", "GATEWAYS", "HOST_UNKNOWN", "MY_DEVICES", "MY_RF", "Metrics", "PROFILES",
           "REFRESHING", "Rf", "SETTINGS", "Tail", "Traffic", "main_text", "metrics_lines", "migration_counts",
           "migration_line", "month_label", "refreshed_line", "rf_status_line", "rf_traffic_line"]
