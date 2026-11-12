"""Прежний путь части `atoms` — тот же модуль, что `awgbot/render/textfmt/atoms.py`, а не
копия: импорт отсюда отдаёт его. Уйдёт вместе с `util/`."""
import sys

from awgbot.render.textfmt import atoms as _same

sys.modules[__name__] = _same
