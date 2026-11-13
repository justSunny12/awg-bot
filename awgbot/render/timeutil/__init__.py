"""
timeutil/ — единый источник времени и все форматтеры.

Правило проекта: любое «сейчас» и любое отображение времени идёт отсюда.

Два пояса:
  • пояс хранения — UTC+3, постоянный (STORE_TZ): всё, что пишется в БД и
    состояние (to_iso, now_iso), — ISO-8601 со смещением +03:00, в каком бы
    поясе бот ни показывал время. Строки одного смещения сравниваются текстом
    (SQL-пороги, сортировки) без ошибки. Читается любое смещение (parse_iso);
    наивные строки без смещения (наследие) — как UTC+3;
  • пояс показа — пояс хоста или ключ timezone в app.yaml (config.TZ,
    common/clock.py): в нём «сейчас», форматтеры, расписания и тихие часы.
Моменты из линка — ISO со смещением или unix-время; показ пересчитывает их в
пояс показа.

Пояс показа — настройка установки, а `render` настроек не читает: его ставит
прежний путь `awgbot.util.timeutil` при своём импорте (TZ — пояс из config). До
того TZ — пояс хоста (то же, что config.TZ без ключа timezone): пакет годится и
там, где установки нет. Порога «на связи» здесь нет вовсе: правило — у агента,
форматтерам давности (`fmt_ago`, `fmt_handshake`) его ответ приходит аргументом.
Прежний путь — тот же объект пакета, не копия: подмена `timeutil.now` /
`timeutil.TZ` по любому из двух имён видна всем.

Арифметика — через абсолютное время: Python для двух aware-дат с одним и тем
же tzinfo считает разность и сравнение по стенным часам, и в поясе с летним
временем интервал через переход врёт на час. Разность моментов — elapsed(),
сдвиг момента на секунды — shift().

Метка пояса — у каждого времени, которое видит человек: «12.10 18:00
(UTC+5)», «08:08:14 (UTC+5)», «20:00 (UTC+5)»; у чистой даты и относительного
(«5 мин назад», «ост. 3 дн.») — нет; у кнопок — нет (label=False).

Части пакета: zone — метка пояса; clock — «сейчас», ISO, ввод, периоды,
арифметика; fmt — форматтеры экранов; awg — давность хендшейка, старт сервиса, аптайм. Части
зовут через пакет всё, что подменяют тесты (pkg.now(), pkg.TZ): заморозка
часов в эталонах подменяет timeutil.now, и форматтеры соседнего модуля
обязаны её видеть.
"""

from __future__ import annotations

from datetime import timedelta, timezone, tzinfo

from awgbot.common import clock as _zone_mod

TZ: tzinfo = _zone_mod.host_zone()[0]            # пояс показа (ставит прежний путь — из config)
STORE_TZ = timezone(timedelta(hours=3))          # пояс хранения — UTC+3, постоянный

from .zone import tz_label, tz_tail  # noqa: E402
from .clock import (now, now_iso, to_iso, parse_iso, parse_dt_sec, fmt_dt_input, elapsed, shift,  # noqa: E402
                    add_period, period_minutes, remaining_seconds, ceil_days, epoch_seconds)
from .fmt import (fmt_dt_ui, fmt_clock_ui, fmt_hour_ui, fmt_refreshed, fmt_end_ui, fmt_date_ui, fmt_date_yy, fmt_period_ui, age_short, age_ago,  # noqa: E402
                  iso_clock, iso_dt, iso_dt_input, iso_date_yy, iso_date_ui,
                  fmt_ago, first_of_next_month_str, in_quiet_hours, _plural_ru, fmt_remaining,
                  remaining_brief, fmt_remaining_short, brief_units)
from .awg import fmt_handshake, parse_started_at, fmt_uptime  # noqa: E402

__all__ = [
    "TZ", "STORE_TZ", "tz_label", "tz_tail",
    "now", "now_iso", "to_iso", "parse_iso", "parse_dt_sec", "fmt_dt_input", "elapsed", "shift",
    "add_period", "period_minutes", "remaining_seconds", "ceil_days", "epoch_seconds",
    "fmt_dt_ui", "fmt_clock_ui", "fmt_hour_ui", "fmt_refreshed", "fmt_end_ui", "fmt_date_ui", "fmt_date_yy", "fmt_period_ui", "age_short", "age_ago",
    "iso_clock", "iso_dt", "iso_dt_input", "iso_date_yy", "iso_date_ui",
    "fmt_ago", "first_of_next_month_str", "in_quiet_hours", "_plural_ru", "fmt_remaining",
    "remaining_brief", "fmt_remaining_short", "brief_units",
    "fmt_handshake", "parse_started_at", "fmt_uptime",
]
