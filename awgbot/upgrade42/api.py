"""api.py — договор части `upgrade42` в сборке агента (сервер и шлюз).

Операция одна — чтение хода для показа (бот: строка «⬆️ Обновления» и карточка голого шлюза; терминал:
`awg-bot rollback` печатает ход). Всё остальное пакет делает тактами, задачей и портами соседей
(`serves.py`): действий по проводу агента у пакета нет — ход начинает кнопка 4.2.0 или `awg-bot update`, ручной
возврат просит часть установщика файлом (`journal.ASK`), одиночное обновление — порт `slots.ForeignUpdate`.

Класс времени — мгновенная (файл журнала). Журнал не по форме — `failed{why: journal, path}` (не «хода нет»).
"""
from __future__ import annotations

from typing import Final, Protocol

from awgbot.agent.access.model import ADMINS, ON_HOST, rule
from awgbot.proto.ops import read
from awgbot.upgrade42.model import View


class Api(Protocol):
    @read
    @rule(ADMINS, via=ON_HOST)
    def state(self) -> View | None:
        """Ход переезда: фаза, участники, голые шлюзы, срок ручного возврата. `None` — журнала нет. На шлюзе —
        тоже `None` (журнал шлюза в вид не входит: показывать его некому — бот шлюза о переезде не говорит)."""
        ...


SERVED: Final = {"server": frozenset({"state"}), "gateway": frozenset({"state"})}

__all__ = ["Api", "SERVED"]
