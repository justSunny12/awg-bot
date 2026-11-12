"""Прежний путь части `github` — тот же модуль, что `awgbot/agent/updates/github/fetch.py`,
а не копия: импорт отсюда отдаёт его, и подмены атрибутов модуля (`_RETRY_PAUSE`,
`_read_meta`, `net4.urlopen`) доходят до тела.

Здесь — то, чего части агента иметь нельзя: соседи прежнего слоя (настройки
установки, сеть «только IPv4», часы показа), пакет прежнего пути — узел подмен,
через который тело зовёт сеть, — и два наследника `bytes` (сторож наследования
частей их не пускает). Всё это ставится модулю тела его именами при импорте.
"""
from __future__ import annotations

import importlib
import sys
from typing import Any

from awgbot.common import config
from awgbot.util import net4

from awgbot.agent.updates.github import fetch as _same


class Asset(bytes):
    """Скачанная поставка и файл её подписи (`.sig`; пусто — у выпуска его
    нет): байты для всех, кому нужен архив, подпись — установке."""
    sig: bytes = b""


class Body(bytes):
    """Тело ответа и его заголовки (.headers; у подставных ответов — пусто):
    байты для всех, кому нужно тело, а список выпусков читает из заголовков
    ссылку на следующую страницу."""
    headers: dict = {}


class _Late:
    """Модуль, который тело прежде импортировало внутри функции: импорт — в момент
    обращения, как было."""

    __slots__ = ("_name",)

    def __init__(self, name: str) -> None:
        self._name = name

    def __getattr__(self, attr: str) -> Any:
        return getattr(importlib.import_module(self._name), attr)


_same.config = config
_same.net4 = net4
_same.timeutil = _Late("awgbot.util.timeutil")
_same.Asset = Asset
_same.Body = Body
_same._package = sys.modules[__package__]      # пакет прежнего пути: он уже в импорте, его части — следом
sys.modules[__name__] = _same
