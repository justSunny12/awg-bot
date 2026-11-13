"""Прежний путь слушателя вебхука гостевого экземпляра — тот же модуль, что
`awgbot/bot/tg/webhook.py`, а не копия: импорт отсюда отдаёт его, и подмена атрибута по
прежнему имени (`load_conf`, `load_pool`, `WebhookServer`, `WATCH_SECONDS`) доходит до кода.

Здесь же — то, чего боту импортировать нельзя: хранилище гостя (`infra/rsvzone`: файлы
вебхука и пула адресов Telegram). Прежде оно импортировалось внутри функций — и сейчас
берётся в момент обращения, подмена путей файлов в хранилище видна. Часы — прежним путём
`util/timeutil`, как прежде при импорте этого модуля: он ставит пояс показа из настроек.
Уйдёт вместе со сборкой процессов в `runtime/main`.
"""
from __future__ import annotations

import sys
from typing import Any

from awgbot.bot.tg import webhook as _same
from awgbot.util import timeutil  # noqa: F401 — пояс показа из настроек, как прежде при импорте


class _RsvZone:
    """`awgbot.infra.rsvzone` при каждом обращении: без кругового импорта при загрузке."""

    def __getattr__(self, name: str) -> Any:
        from awgbot.infra import rsvzone
        return getattr(rsvzone, name)


_same.rsvzone = _RsvZone()
sys.modules[__name__] = _same
