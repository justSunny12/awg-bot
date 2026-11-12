"""Прежний путь упаковки пакета переезда — тот же модуль, что
`awgbot/agent/reserve/package/seal.py`, а не копия: импорт отсюда отдаёт его, и
подмены атрибутов модуля (`new_k` и прочие) доходят до тела."""
import sys

from awgbot.agent.reserve.package import seal as _same

sys.modules[__name__] = _same
