"""fmt.py — часть пакета reserve (см. __init__): общие помощники уведомлений
пары серверов — экранирование, имя сервера «…», время в поясе показа (пояс —
аргументом `tz`). Отдельно — их берут все части и сам `pair`; общий модуль без
встречного импорта фасада."""
from __future__ import annotations

import html
from datetime import tzinfo
from typing import Any

from awgbot.render.moment import iso_clock


def _e(s: Any) -> str:
    return html.escape(str(s or ""), quote=False)


def _n(name: str) -> str:
    return f"«{_e(name)}»"


def _when(iso: Any, *, tz: tzinfo) -> str:
    """Время «18:00 (UTC+5)»; пусто или не разобрать — пусто."""
    return iso_clock(iso, tz)
