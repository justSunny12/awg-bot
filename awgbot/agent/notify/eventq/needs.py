"""needs.py — порты модуля notify.eventq: что он ждёт от других модулей.

Исполнение каждого порта названо в его докстроке; привязка `Bind` — в сборке.
"""
from __future__ import annotations

from typing import Annotated, Protocol

from awgbot.agent.identity.model import Adapter
from awgbot.proto.types import Max


class Mailer(Protocol):
    """Порт: почтальон — письмо администратору по событию. Исполнение — `notify.mail`
    (`mail/serves.py::Mailer`).
    Почему порт, а не `wake`: письмо и есть исход события — отметка письма ставится до отправки
    и снимается при неудаче."""

    def alert(self, text: Annotated[str, Max(4096)], queued_at: Annotated[str, Max(40)]) -> bool:
        """Письмо с простой формой события; `queued_at` — момент события, если письмо уходит
        не сразу (пусто — сразу). Ответ — ушло ли."""


class Presence(Protocol):
    """Порт: положение интерфейса установки — для очереди ядра (`Events.own_channel_by(own)`, шаг
    старта `notify.eventq.channel`). Сервер — `eventq/serves.py::Always` (свой канал есть всегда:
    адаптера может не быть — «настроить позже», события ждут по срокам); шлюз —
    `gw/mon/serves.py::Presence` (два положения шлюза — шапка `gw/mon/api.py`). Почему порт: факт
    знает модуль выше (адаптер Telegram и открытый диалог), а очередь спрашивает его при каждом выпуске."""

    def own(self) -> bool:
        """Свой канал есть: адаптер включён и администратор открыл диалог с нынешним ботом. Ложь —
        действия «после доставки» с `eager` исполняются при выпуске."""


class Dialog(Protocol):
    """Порт: нынешний адаптер интерфейса — для правила «диалог открыт» (`wait`, `waiting`). Исполнение —
    `channels/telegram/serves.py::Dialog` во всех ролях (по `channels.telegram.adapter()`). Почему порт:
    адаптер знает модуль выше, а очередь спрашивает его при каждой выдаче строк."""

    def adapter(self) -> Adapter | None:
        """Нынешний адаптер — `telegram:<номер бота>`; адаптера нет или бот ещё не назвал себя — `None`
        (правило не действует: строки отдаются)."""
