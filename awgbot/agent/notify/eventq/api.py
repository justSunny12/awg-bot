"""api.py — договор модуля notify.eventq: очередь событий для терминала.

Терминал — тоже подписчик очереди (`cli`): он читает последние события с их
исходами доставки и ждущие события администратора, а показанные в терминале
ждущие подтверждает — как интерфейс подтверждает доставленные им. Ждущим
администратора считается только событие ему: события пользователям и
администратору второго сервера терминал не показывает как свои и не
подтверждает.
"""
from __future__ import annotations

from typing import Annotated, Protocol

from awgbot.agent.notify.eventq.model import PAGE, Area, Count, Entry, Seq, Waiting
from awgbot.proto.ops import act, read
from awgbot.proto.types import Max, Min


class Api(Protocol):
    @read
    def recent(self, last: Count = 20, area: Area = "", before: Annotated[int, Min(0)] = 0) -> list[Entry]:
        """Последние `last` событий по порядку выпуска, с исходами доставки; `area` — только
        этой области каталога (её нет в каталоге — `failed{why: area}`); `before` — только
        с номером меньше (следующая страница вглубь), 0 — без предела."""

    @read
    def pending(self, area: Area = "") -> Waiting:
        """Ждущие события администратору по порядку выпуска — без сводки; срок которых
        вышел — не ждут. `area` — только этой области."""

    @act
    def ack(self, seqs: Annotated[list[Seq], Min(1), Max(PAGE)]) -> int:
        """Подтвердить доставку показанных в терминале: каждая строка, которая ещё ждёт и
        адресована администратору, — доставлена подписчиком `cli` (с действием «после
        доставки» события); прочие пропускаются. Ответ — сколько подтверждено."""
