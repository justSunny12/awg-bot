"""Прежний путь часов и форматтеров времени — тот же пакет, что `awgbot/render/timeutil/`,
а не копия: `awgbot.util.timeutil` и каждая его часть (`.clock`, `.fmt`, `.zone`, `.awg`)
отдают те же объекты модулей, и подмена по прежнему пути (`timeutil.now`, `timeutil.TZ`)
доходит до форматтеров, которые зовут их через пакет.

Части здесь не лежат: имена частей — те же модули `render`, записанные под прежними
именами (иначе импорт части по прежнему пути собрал бы второй модуль).

Здесь же — то, чего `render` читать нельзя: настройки установки. Пояс показа берётся из
config при импорте, как прежде (`TZ = config.TZ`), модулю awg ставится common.settings —
порог онлайна он читает в момент вызова.
"""
from __future__ import annotations

import sys
from typing import TYPE_CHECKING

from awgbot.common import config, settings

from awgbot.render import timeutil as _same
from awgbot.render.timeutil import awg, clock, fmt, zone

# части прежнего пакета — по порядку файлов прежнего каталога
PARTS = (awg, clock, fmt, zone)

_same.TZ = config.TZ
awg.settings = settings

for _part in PARTS:
    sys.modules[f"{__name__}.{_part.__name__.rsplit('.', 1)[1]}"] = _part
sys.modules[__name__] = _same

if TYPE_CHECKING:                       # имена пакета — проверке типов модулей прежнего пути (подмена ей не видна)
    from awgbot.render.timeutil import (  # noqa: F401
        STORE_TZ, TZ, _plural_ru, add_period, age_ago, age_short, brief_units, ceil_days, elapsed, epoch_seconds,
        first_of_next_month_str, fmt_ago, fmt_clock_ui, fmt_date_ui, fmt_date_yy, fmt_dt_input, fmt_dt_ui,
        fmt_end_ui, fmt_handshake, fmt_hour_ui, fmt_period_ui, fmt_refreshed, fmt_remaining, fmt_remaining_short,
        fmt_uptime, handshake_is_online, in_quiet_hours, iso_clock, iso_date_ui, iso_date_yy, iso_dt, iso_dt_input,
        now, now_iso, parse_dt_sec, parse_iso, parse_started_at, period_minutes, remaining_brief,
        remaining_seconds, shift, to_iso, tz_label, tz_tail)

    __all__ = [
        "STORE_TZ", "TZ", "_plural_ru", "add_period", "age_ago", "age_short", "brief_units", "ceil_days", "elapsed",
        "epoch_seconds", "first_of_next_month_str", "fmt_ago", "fmt_clock_ui", "fmt_date_ui", "fmt_date_yy",
        "fmt_dt_input", "fmt_dt_ui", "fmt_end_ui", "fmt_handshake", "fmt_hour_ui", "fmt_period_ui", "fmt_refreshed",
        "fmt_remaining", "fmt_remaining_short", "fmt_uptime", "handshake_is_online", "in_quiet_hours", "iso_clock",
        "iso_date_ui", "iso_date_yy", "iso_dt", "iso_dt_input", "now", "now_iso", "parse_dt_sec", "parse_iso",
        "parse_started_at", "period_minutes", "remaining_brief", "remaining_seconds", "shift", "to_iso", "tz_label",
        "tz_tail"]
