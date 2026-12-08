"""registry.py — живые сессии слушателя по слотам: обычная (или соединение чужой формы у поставщика) и сессия
сопряжения — по одной на слот.

Вторая сессия того же вида вытесняет первую (шлюз перезагрузился, прежняя висит): реестр отдаёт вытесненную, её
закрывает тот, кто ставил новую. Поставить в реестр можно только сессию, прошедшую первое слово с подписью: голый
TCP с адреса шлюза живую сессию не рвёт. Запись о сессии в базе ведёт только сессия, стоящая в реестре: снятая
вытеснением своё закрытие не пишет — запись уже у новой.
"""
from __future__ import annotations

import threading
from typing import Final

from awgbot.agent.slots.channel.session import Sess


class Registry:
    def __init__(self) -> None:
        self._lock: Final = threading.Lock()
        self._live: dict[int, Sess] = {}          # обычная сессия слота или соединение чужой формы
        self._join: dict[int, Sess] = {}          # сессия сопряжения заявки слота
        self._turns: dict[int, threading.RLock] = {}

    def turn(self, slot: int) -> threading.RLock:
        """Замок смены сессий слота: открытие новой и закрытие прежней идут по очереди."""
        with self._lock:
            return self._turns.setdefault(int(slot), threading.RLock())

    def _table(self, sess: Sess) -> dict[int, Sess]:
        return self._join if sess.kind == "join" else self._live

    def put(self, sess: Sess) -> Sess | None:
        """Поставить; ответ — вытесненная сессия того же вида (закрыть её — зовущему)."""
        with self._lock:
            table = self._table(sess)
            old = table.get(sess.slot)
            table[sess.slot] = sess
        return old if old is not sess else None

    def off(self, sess: Sess) -> bool:
        """Снять, если стоит именно она; ответ — стояла ли."""
        with self._lock:
            table = self._table(sess)
            if table.get(sess.slot) is not sess:
                return False
            del table[sess.slot]
            return True

    def has(self, sess: Sess) -> bool:
        with self._lock:
            return self._table(sess).get(sess.slot) is sess

    def live(self, slot: int) -> Sess | None:
        """Обычная сессия слота, принявшая приветствие, отправившая первое слово открытия (`role`) и живая;
        соединение чужой формы — не она. До первого слова сессии нет для слов частей и верхних: иначе их слово
        стало бы первым — раньше шага смены ключей, и шлюз закрепил бы выбор не тех ключей."""
        with self._lock:
            got = self._live.get(int(slot))
        return got if got is not None and _ready(got) else None

    def held(self, slot: int) -> Sess | None:
        """Обычная сессия слота, принявшая приветствие и живая, — и до первого слова открытия: её ключ сверяет шаг
        смены ключей, который идёт раньше первого слова."""
        with self._lock:
            got = self._live.get(int(slot))
        return got if got is not None and got.kind == "slot" and got.opened and got.alive else None

    def lives(self) -> dict[int, Sess]:
        """Все сессии, которые `live` назвал бы живыми, — по слотам, одним чтением."""
        with self._lock:
            got = list(self._live.values())
        return {s.slot: s for s in got if _ready(s)}

    def join(self, slot: int) -> Sess | None:
        with self._lock:
            got = self._join.get(int(slot))
        return got if got is not None and got.alive else None

    def all(self) -> list[Sess]:
        with self._lock:
            return [*self._live.values(), *self._join.values()]

    def of_slot(self, slot: int) -> list[Sess]:
        with self._lock:
            return [s for s in (self._live.get(int(slot)), self._join.get(int(slot))) if s is not None]


def _ready(sess: Sess) -> bool:
    return sess.kind == "slot" and sess.opened and sess.role_sent is not None and sess.alive


__all__ = ["Registry"]
