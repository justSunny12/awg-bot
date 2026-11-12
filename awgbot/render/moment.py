"""moment.py — момент в словах, общий у агента и бота: время «08:08 (UTC+5)»,
дата «12.10» / «15.11.26», метка пояса и разбор ISO-строки хранения.

Пояс показа — настройка установки, а `render` настроек не читает: пояс
приходит аргументом `tz`, «сейчас» (где нужен текущий год) — аргументом `ref`.
Часы и форматтеры экранов (`render/timeutil`) берут пояс и «сейчас» сами и зовут эти функции:
логика одна.

Пояс хранения постоянный, UTC+3: наивные строки (наследие, без смещения) так
и писались.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone, tzinfo
from typing import Any

STORE_TZ = timezone(timedelta(hours=3))          # пояс хранения — UTC+3, постоянный


def parse_iso(s: str, tz: tzinfo, *, store: tzinfo = STORE_TZ) -> datetime:
    """ISO-строка из БД или линка (любое смещение) → aware-datetime в поясе
    показа tz. Наивные строки (без смещения, наследие) — как пояс хранения:
    так они и писались."""
    dt = datetime.fromisoformat(s)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=store)
    return dt.astimezone(tz)


def tz_label(at: datetime, tz: tzinfo) -> str:
    """«UTC+3», «UTC+5:30», «UTC-3:30», «UTC» — смещение пояса tz в момент at:
    в поясе с летним временем у двух моментов одного экрана метки бывают
    разными, и это верно. Часы без ведущего нуля, минуты — только не ноль,
    минус — ASCII (копируется и ищется), нулевое смещение — «UTC» без цифры;
    секунды смещения округляются до минуты."""
    dt = at.astimezone(tz)
    off = dt.utcoffset()
    minutes = round(off.total_seconds() / 60) if off is not None else 0
    if not minutes:
        return "UTC"
    sign = "-" if minutes < 0 else "+"
    h, m = divmod(abs(minutes), 60)
    return f"UTC{sign}{h}" + (f":{m:02d}" if m else "")


def tz_tail(at: datetime, tz: tzinfo) -> str:
    """« (UTC+3)» — хвост сразу после времени (через пробел, в скобках)."""
    return f" ({tz_label(at, tz)})"


def fmt_clock_ui(dt: datetime, tz: tzinfo, *, seconds: bool = False, label: bool = True) -> str:
    """Время без даты: «08:08 (UTC+5)», с секундами — всегда «08:08:14 (UTC+5)»
    (строка «обновлено …»). Метка — этого момента."""
    dt = dt.astimezone(tz)
    return dt.strftime("%H:%M:%S" if seconds else "%H:%M") + (tz_tail(dt, tz) if label else "")


def fmt_date_ui(dt: datetime, tz: tzinfo, ref: datetime) -> str:
    """Дата для экранов: «12.10», год не как у ref — «12.10.27»."""
    dt = dt.astimezone(tz)
    ref = ref.astimezone(tz)
    return dt.strftime("%d.%m") + ("" if dt.year == ref.year else dt.strftime(".%y"))


def fmt_dt_ui(dt: datetime, tz: tzinfo, ref: datetime | None, *, seconds: bool = False,
              label: bool = True, year: bool = False) -> str:
    """Дата и время для экранов: «12.10 18:00 (UTC+5)». Год — двумя цифрами и
    только когда он не текущий (`ref` — «сейчас», `None` — часы показа):
    «12.10.27 18:00 (UTC+5)»; year=True — всегда (письма: лежат в ящике годами).
    Секунды — только по просьбе и только когда не :00. Метка пояса — этого
    момента (label=False — без неё)."""
    dt = dt.astimezone(tz)
    date = dt.strftime("%d.%m.%y") if year else fmt_date_ui(dt, tz, ref or datetime.now(tz))
    clock = dt.strftime("%H:%M") + (dt.strftime(":%S") if seconds and dt.second else "")
    return f"{date} {clock}" + (tz_tail(dt, tz) if label else "")


def fmt_end_ui(dt: datetime, tz: tzinfo, ref: datetime) -> str:
    """Дата ОКОНЧАНИЯ срока (подписка, пауза): со временем и меткой пояса только
    в месяце ref — «12.10 18:00 (UTC+5)»; дальше время не важно — «12.11»,
    «12.10.27» (дата без метки). Исключение — срок на следующий за ref день: на
    стыке месяцев час отключения терять нельзя."""
    dt = dt.astimezone(tz)
    ref = ref.astimezone(tz)
    if (dt.year, dt.month) == (ref.year, ref.month) or dt.date() <= (ref + timedelta(days=1)).date():
        return fmt_dt_ui(dt, tz, ref)
    return fmt_date_ui(dt, tz, ref)


def fmt_date_yy(dt: datetime, tz: tzinfo) -> str:
    """Дата с годом двумя цифрами всегда: «15.11.26» (сроки в строках журнала данных,
    подпись копии — она же тело письма: там, где год нужен независимо от текущего;
    на экранах — fmt_date_ui)."""
    return dt.astimezone(tz).strftime("%d.%m.%y")


# ── то же из ISO-строки (БД, состояние, линк) ────────────────────────────────
# Текстам нужен момент, который лежит строкой и может быть пустым или битым:
# тогда показывают fallback, а не падают («с …» просто не выводится).

def iso_clock(iso: Any, tz: tzinfo, fallback: str = "", **kw: bool) -> str:
    """fmt_clock_ui по ISO-строке: «08:08 (UTC+5)»; пусто или не разобрать — fallback."""
    try:
        at = parse_iso(iso, tz)
        return fmt_clock_ui(at, tz, **kw)
    except (ValueError, TypeError):
        return fallback


def iso_dt(iso: Any, tz: tzinfo, ref: datetime | None, fallback: str = "", **kw: bool) -> str:
    """fmt_dt_ui по ISO-строке: «12.10 18:00 (UTC+5)»; пусто или не разобрать — fallback."""
    try:
        at = parse_iso(iso, tz)
        return fmt_dt_ui(at, tz, ref, **kw)
    except (ValueError, TypeError):
        return fallback


def iso_date_yy(iso: Any, tz: tzinfo, fallback: str = "") -> str:
    """fmt_date_yy по ISO-строке: «15.11.26» в поясе tz; пусто или не
    разобрать — fallback."""
    try:
        at = parse_iso(iso, tz)
        return fmt_date_yy(at, tz)
    except (ValueError, TypeError):
        return fallback
