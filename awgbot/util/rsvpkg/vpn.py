"""Прежний путь части VPN пакета переезда — тот же модуль, что
`awgbot/agent/reserve/package/vpn.py`, а не копия: импорт отсюда отдаёт его, и
подмены атрибутов модуля доходят до тела."""
import sys

from awgbot.agent.reserve.package import vpn as _same

sys.modules[__name__] = _same
