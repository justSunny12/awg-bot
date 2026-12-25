"""
clock.py — часовой пояс показа: из ключа timezone настроек агента или пояс хоста.

Пояс показа — пояс хоста, на котором работает роль (то же, что `timedatectl`);
ключ `timezone` (`agent/schedule.yaml`) — явное переопределение. Значение ключа
читает вызывающий и передаёт строкой: имя базы поясов или сдвиг «UTC+3».
Смена ключа действует сразу, смена пояса хоста — после перезапуска процесса.
Пояс хранения от этого не зависит — он постоянный, UTC+3.

Порядок определения пояса хоста: переменная окружения TZ (без ведущего «:»;
юнит её не ставит — её ставят тесты) → ссылка /etc/localtime (имя — хвост
цели ссылки после «zoneinfo/», как у timedatectl; полный путь — запасом) →
/etc/localtime обычным файлом (правила из файла; имя — из /etc/timezone, если
правила те же, иначе без имени) → /etc/timezone (нет /etc/localtime) → UTC.

Нераспознанный ключ — не отказ старта: бот — единственный канал управления,
лежащий бот хуже сдвинутых меток. Берётся пояс хоста, источник — conf_bad,
значение ключа — в bad_value (предупреждение в журнале и в «🔧 Сервис»).

Модуль без зависимостей внутри пакета: его берут и `render`, и агент.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone, tzinfo
from typing import Mapping, Optional
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

LOCALTIME = "/etc/localtime"
TIMEZONE_FILE = "/etc/timezone"


@dataclass(frozen=True)
class Zone:
    tz: tzinfo          # пояс показа
    name: str           # «Asia/Yekaterinburg», «UTC+3»; "" — пояс хоста без имени
    source: str         # "conf" — из ключа, "host" — пояс хоста, "conf_bad" — ключ не распознан
    host_name: str      # имя пояса хоста ("" — без имени)
    bad_value: str      # нераспознанное значение ключа ("" — ключ распознан или его нет)


def load(name: str) -> Optional[tzinfo]:
    """Пояс по имени базы поясов или None: имени нет в базе, оно пустое или
    это путь вне базы (ZoneInfo бросает ValueError)."""
    if not name:
        return None
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError, OSError):
        return None


_OFFSET = re.compile(r"UTC([+-])(\d{1,2})(?::(\d{2}))?")


def named(name: str) -> Optional[tzinfo]:
    """Пояс по имени базы поясов или сдвигу «UTC±Ч[:ММ]», «UTC»; не разобрать — None. Сдвиг вне суток
    («UTC+25») — тоже None: `timezone()` его не берёт."""
    found = load(name)
    if found is not None:
        return found
    offset = _OFFSET.fullmatch(name.strip())
    if offset is not None:
        sign = 1 if offset.group(1) == "+" else -1
        try:
            return timezone(sign * timedelta(hours=int(offset.group(2)), minutes=int(offset.group(3) or 0)))
        except ValueError:
            return None
    return timezone.utc if name.strip() == "UTC" else None


def show_zone(name: str, fallback: tzinfo) -> tzinfo:
    """Пояс показа по имени из настроек установки (`named`); не разобрать — `fallback`, который называет
    вызывающий (у агента — пояс хранения): нераспознанное имя — не отказ, лежащий такт хуже сдвинутой на
    час границы суток."""
    found = named(name)
    return fallback if found is None else found


OFFSET_FROM, OFFSET_TO = timedelta(hours=-12), timedelta(hours=14)      # поясов вне этих сдвигов на Земле нет


def written(text: str) -> Optional[str]:
    """Введённый человеком пояс → слово ключа: имя базы поясов — как есть, сдвиг «UTC+3», «UTC-3:30» — от −12 до
    +14 часов, без лишних нулей; пустое — пусто («как у хоста»). Не пояс — None."""
    name = text.strip()
    if not name or load(name) is not None:
        return name
    offset, tz = _OFFSET.fullmatch(name), named(name)
    if offset is None or tz is None or int(offset.group(3) or 0) > 59:
        return None
    shift = tz.utcoffset(None) or timedelta(0)
    if not OFFSET_FROM <= shift <= OFFSET_TO:
        return None
    hours, minutes = int(offset.group(2)), int(offset.group(3) or 0)
    return "UTC" if not shift else f"UTC{offset.group(1)}{hours}" + (f":{minutes:02d}" if minutes else "")


def _name_from_path(path: str) -> str:
    """«/usr/share/zoneinfo/Asia/Yekaterinburg» → «Asia/Yekaterinburg»;
    каталоги posix/ и right/ базы — те же поясы."""
    _, sep, tail = path.partition("zoneinfo/")
    if not sep:
        return ""
    for pre in ("posix/", "right/"):
        if tail.startswith(pre):
            tail = tail[len(pre):]
    return tail


def host_zone(env: Optional[Mapping[str, str]] = None, localtime: str = LOCALTIME,
              timezone_file: str = TIMEZONE_FILE) -> tuple[tzinfo, str]:
    """(пояс, имя) хоста; имя пустое, когда /etc/localtime — копия файла
    пояса, а не ссылка. Ничего не нашлось — UTC с именем «UTC». Пути и
    окружение — параметрами: тесты подменяют их, а не ФС хоста."""
    env = os.environ if env is None else env
    name = (env.get("TZ") or "").strip().lstrip(":")
    tz = load(name)
    if tz is not None:
        return tz, name
    if os.path.islink(localtime):
        # сначала цель ссылки как она записана — так имя берёт timedatectl;
        # полный путь — когда ссылка относительная или ведёт через синоним
        for path in (os.readlink(localtime), os.path.realpath(localtime)):
            name = _name_from_path(path)
            tz = load(name)
            if tz is not None:
                return tz, name
    try:
        with open(timezone_file, encoding="utf-8") as f:
            named = f.read().strip()
    except OSError:
        named = ""
    try:
        with open(localtime, "rb") as f:
            rules = ZoneInfo.from_file(f)
    except (OSError, ValueError):
        rules = None
    if rules is not None:
        # правила — из самого /etc/localtime; имя Debian — только если оно о том же
        named_tz = load(named)
        return (named_tz, named) if named_tz is not None and same_rules(named_tz, rules) else (rules, "")
    tz = load(named)
    if tz is not None:
        return tz, named
    return timezone.utc, "UTC"


def same_rules(a: tzinfo, b: tzinfo, at: Optional[datetime] = None) -> bool:
    """Один и тот же пояс по сути: смещения совпадают сейчас и через каждые три
    месяца года вперёд (синонимы имён, копия файла пояса, летнее время)."""
    at = at or datetime.now(timezone.utc)
    moments = [at + timedelta(days=91 * k) for k in range(5)]
    return all(m.astimezone(a).utcoffset() == m.astimezone(b).utcoffset() for m in moments)


def resolve(conf_value: str, env: Optional[Mapping[str, str]] = None, localtime: str = LOCALTIME,
            timezone_file: str = TIMEZONE_FILE) -> Zone:
    """Пояс бота: ключ timezone (пустая строка — ключа нет), иначе пояс хоста (`env`, пути — как у `host_zone`)."""
    # именами: подмена `host_zone` в тестах принимает только именованные
    host_tz, host_name = host_zone(env=env, localtime=localtime, timezone_file=timezone_file)
    conf_value = (conf_value or "").strip()
    if not conf_value:
        return Zone(host_tz, host_name, "host", host_name, "")
    tz = named(conf_value)
    if tz is None:
        return Zone(host_tz, host_name, "conf_bad", host_name, conf_value)
    return Zone(tz, conf_value, "conf", host_name, "")
