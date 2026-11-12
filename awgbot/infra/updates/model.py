"""Прежний путь части `model` — тот же модуль, что `awgbot/agent/updates/github/release.py`,
а не копия: импорт отсюда отдаёт его, и подмены атрибутов модуля доходят до тела."""
import sys

from awgbot.agent.updates.github import release as _same

sys.modules[__name__] = _same
