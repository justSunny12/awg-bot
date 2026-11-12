"""Прежний путь части слушателя канала — тот же модуль, что `awgbot/agent/slots/channel/rekey.py`,
а не копия: импорт отсюда отдаёт его, и подмены атрибутов модуля доходят до кода."""
import sys

from awgbot.agent.slots.channel import rekey as _same

sys.modules[__name__] = _same
