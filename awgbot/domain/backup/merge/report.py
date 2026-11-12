"""Прежний путь части `report` — тот же модуль, что `awgbot/agent/backups/merge/report.py`,
а не копия: импорт отсюда отдаёт его, и подмены атрибутов модуля доходят до тела."""
import sys

from awgbot.agent.backups.merge import report as _same

sys.modules[__name__] = _same
