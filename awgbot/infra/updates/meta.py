"""Прежний путь части `meta` — тот же модуль, что `awgbot/agent/updates/github/meta.py`,
а не копия: импорт отсюда отдаёт его, и подмены атрибутов модуля доходят до тела."""
import sys

from awgbot.agent.updates.github import meta as _same

sys.modules[__name__] = _same
