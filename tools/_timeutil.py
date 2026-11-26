"""Часы и форматтеры времени для инструментов терминала — пакет `awgbot.render.timeutil` с поясом
показа установки.

`render` настроек не читает: без этой строки инструмент показывал бы время в поясе хоста, а не в
поясе из ключа `timezone` в app.yaml, как бот. Пояс ставится один раз при импорте — тот же объект
пакета, поэтому его видят и форматтеры `render.timeutil.fmt`.
"""
from __future__ import annotations

from awgbot.common import config
from awgbot.render import timeutil

timeutil.TZ = config.TZ

__all__ = ["timeutil"]
