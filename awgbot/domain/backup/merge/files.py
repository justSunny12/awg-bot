"""Прежний путь части `files` — тот же модуль, что `awgbot/agent/backups/merge/files.py`,
а не копия: импорт отсюда отдаёт его, и подмены атрибутов модуля доходят до тела.

Разбор конфигов AWG ставится модулю его именем — в момент обращения, как его давал
импорт внутри функции."""
import sys

from awgbot.agent.backups.merge import files as _same

from . import _Late

_same.parsers = _Late("awgbot.infra.awg.parsers")
sys.modules[__name__] = _same
