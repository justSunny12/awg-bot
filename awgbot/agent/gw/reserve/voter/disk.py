"""disk.py — что голосующий держит между перезапусками агента (`votes`): известная эпоха линии (`e_known` — факт) и
поднятая по `qtake` (`e_take` — отдельно, её снимают `qrel` и `state{idle}`), обязательства «нет» — только эпохой,
взгляды зондов.

Эпоха из слова или ответа не дальше известной на `EPOCH_STEP_MAX`: скачок на тысячи принятым завёл бы линию под
эпоху, которой никто не держит. Поднятая по `qtake` лежит отдельно от факта: лежала бы в `e_known` — после
перезапуска стала бы фактом, и откат был бы невозможен. Момента обязательства в записи нет: срок идёт в памяти
машины по монотонным часам, после перезапуска — полный заново (часы стены хоста могут прыгнуть в обе стороны).
"""
from __future__ import annotations

from typing import Final, Iterable

from awgbot.agent.gw.reserve._ctx import Ctx
from awgbot.agent.gw.reserve.records import Pledge, ViewMark

EPOCH_STEP_MAX: Final = 1000
EPOCH_CEIL: Final = 2 ** 62


class Disk:
    def __init__(self, ctx: Ctx) -> None:
        self._c: Final = ctx

    def known(self, epochs: Iterable[int]) -> int:
        q = self._c.store.quorum()
        return max([q.e if q is not None else 0, self._c.store.votes().e_known, *epochs])

    def sane(self, e: int, epochs: Iterable[int]) -> bool:
        """Эпоха годится: известной нет (первый документ) или она недалеко впереди."""
        known = self.known(epochs)
        return 0 <= int(e) < EPOCH_CEIL and (known <= 0 or int(e) <= known + EPOCH_STEP_MAX)

    def epoch_persist(self, e: int) -> None:
        """Известная эпоха — факт — на диск; факт не ниже поднятой по qtake — поднятая больше не нужна."""
        with self._c.store.tx():
            if self._c.store.quorum() is None:
                return
            v = self._c.store.votes()
            changed = False
            if v.e_known < int(e):
                v.e_known, changed = int(e), True
            if v.e_take and v.e_take <= int(e):
                v.e_take, changed = 0, True
            if changed:
                self._c.store.votes_put(v)

    def take_persist(self, e: int) -> None:
        with self._c.store.tx():
            if self._c.store.quorum() is None:
                return
            v = self._c.store.votes()
            if v.e_take < int(e):
                v.e_take = int(e)
                self._c.store.votes_put(v)

    def take_unpersist(self) -> None:
        with self._c.store.tx():
            if self._c.store.quorum() is None:
                return
            v = self._c.store.votes()
            if v.e_take:
                v.e_take = 0
                self._c.store.votes_put(v)

    def pledge_put(self, name: str, e: int | None) -> None:
        """Эпоха обязательства зонда в запись; `None` — запись прочь. Та же эпоха не переписывается: повторное
        «нет» базу не трогает (коммит будил бы снимок серверу на каждом круге опроса)."""
        with self._c.store.tx():
            if self._c.store.quorum() is None:
                return
            v = self._c.store.votes()
            cur = v.pledges.get(name)
            if e is None:
                if cur is None:
                    return
                v.pledges.pop(name, None)
            else:
                if cur is not None and cur.e == int(e):
                    return
                v.pledges[name] = Pledge(int(e))
            self._c.store.votes_put(v)

    def view_put(self, name: str, mark: ViewMark) -> None:
        with self._c.store.tx():
            if self._c.store.quorum() is None:
                return
            v = self._c.store.votes()
            v.views[name] = mark
            self._c.store.votes_put(v)


__all__ = ["Disk", "EPOCH_CEIL", "EPOCH_STEP_MAX"]
