"""Прежний путь части слушателя канала — тот же модуль, что `awgbot/agent/slots/channel/inbound.py`,
а не копия: импорт отсюда отдаёт его, и подмены атрибутов модуля доходят до кода."""
import sys

from awgbot.agent.slots.channel import inbound as _same

sys.modules[__name__] = _same
