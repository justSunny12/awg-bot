"""Прежний путь части `pick` — тот же модуль, что `awgbot/agent/updates/github/pick.py`,
а не копия: импорт отсюда отдаёт его, и подмены атрибутов модуля доходят до тела.
Настройки установки части агента не импортируют — модуль получает их здесь своим именем."""
import sys

from awgbot.common import config

from awgbot.agent.updates.github import pick as _same

_same.config = config
sys.modules[__name__] = _same
