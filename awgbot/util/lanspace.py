"""Прежний путь адресов в туннеле для локальных сетей шлюзов — тот же модуль, что
`awgbot/common/lanspace.py`, а не копия: импорт отсюда отдаёт его, кэш разобранного
пространства и подмены атрибутов модуля — одни. Уйдёт вместе с `util/`."""
import sys

from awgbot.common import lanspace as _same

sys.modules[__name__] = _same
