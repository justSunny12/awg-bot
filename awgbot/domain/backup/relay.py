"""Прежний путь передачи копии через шлюз — тот же модуль, что `awgbot/agent/backups/relay.py`,
а не копия: импорт отсюда отдаёт его, и подмены атрибутов модуля доходят до кода."""
import sys

from awgbot.agent.backups import relay as _same

sys.modules[__name__] = _same
