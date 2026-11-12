"""reserve_fmt.py — часть пакета notices (см. __init__): общие помощники
уведомлений пары серверов — экранирование, имя сервера «…», время по поясу
показа. Отдельно — их берут все части reserve_* и сам reserve; общий модуль
без встречного импорта фасада.

Экранирование и имя — у текстов резерва (`render/reserve/fmt.py`), здесь те же
объекты; время — прежней подписью: пояс показа берёт само."""
from __future__ import annotations

from awgbot.render.reserve.fmt import _e, _n  # noqa: F401  — те же объекты
from awgbot.util import timeutil


def _when(iso: str) -> str:
    """Время «18:00 (UTC+5)»; пусто или не разобрать — пусто."""
    return timeutil.iso_clock(iso)
