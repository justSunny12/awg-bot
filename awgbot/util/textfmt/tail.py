"""Прежний путь части `tail` — тот же модуль, что `awgbot/render/textfmt/tail.py`, а не
копия: импорт отсюда отдаёт его. Уйдёт вместе с `util/`."""
import sys

from awgbot.render.textfmt import tail as _same

sys.modules[__name__] = _same
