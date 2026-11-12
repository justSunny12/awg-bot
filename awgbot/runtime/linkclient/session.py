"""Прежний путь части клиента канала — тот же модуль, что `awgbot/agent/gw/channel/session.py`,
а не копия: импорт отсюда отдаёт его, и подмены атрибутов модуля доходят до кода."""
import sys

from awgbot.agent.gw.channel import session as _same

sys.modules[__name__] = _same
