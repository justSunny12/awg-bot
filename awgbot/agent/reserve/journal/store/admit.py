"""admit.py — что из событий второй стороны вправе лечь в базу.

Событие — образ строки, и применитель кладёт его как есть. Классы колонок у отправителя решают, что он захватывает;
здесь тот же реестр стоит на приёме. Без него запись события была бы записью в любую таблицу и колонку базы: слоты
шлюзов, пара, служебные ключи состояния, строка эпохи, — а значения оттуда идут в конфиги линков и в окружение
программ, работающих от root. Вторая сторона знает ключ журнала, но это не делает её автором данных моего хоста.

Правило одно на оба направления, на применение и на перенос хвоста: событие принимается, если отправитель такого
направления мог его захватить (захват строится из тех же классов):

  таблица        из реестра и с колонками, которые отправитель захватывает; история — только дописка и только от
                 гостя
  колонки        чужие колонки из образа убираются (значения и прежние)
  ключ строки    только колонки первичного ключа; правка и удаление без ключа не принимаются (без него они легли бы
                 на все строки)
  строка         общая для пары (`rows` реестра): образ, назвавший строку этого хоста, не принимается; до
                 существующей местной строки событие не дотянется и так — применитель ставит то же условие в `WHERE`
  состояние      только ключи-решения и только значение
  счётчики       `month`, `period`, `tmerge` — аргументы по форме (метка месяца, номера)

Отвергнутое событие номер не теряет: применитель записывает его без образа и идёт дальше — иначе следующий вечно
просил бы досылку одного и того же.
"""
from __future__ import annotations

import dataclasses
from typing import Final

from awgbot.agent.kernel import state as kstate
from awgbot.agent.reserve.journal.store._rows import ROW_OPS, Ev, Rows, Schema, Values
from awgbot.agent.reserve.journal.store.model import COUNTER_OPS


def _only(values: Values | None, allowed: set[str]) -> Values | None:
    return None if values is None else {c: v for c, v in values.items() if c in allowed}


class Admit:
    """Приём событий второй стороны по классам реестра сборки."""

    def __init__(self, rows: Rows) -> None:
        self._rows: Final = rows
        self._cls: Final = rows.classes
        self._tables: Final = frozenset(self._cls.tables())

    def admit(self, ev: Ev, guest: bool, schema: Schema) -> Ev | None:
        """Событие отправителя (`guest` — он гость) → событие без чужих колонок; не принято — `None`."""
        if ev.op in COUNTER_OPS:
            return ev if self._rows.counter_args(ev.op, ev.k) else None
        if ev.op not in ROW_OPS:
            return None
        # состояние на проводе — одним именем; таблицы состояния базы на провод не выходят
        if ev.t == kstate.WIRE:
            if set(ev.k) != {"key"} or not self._rows.is_decision_key(ev.k["key"]):
                return None
            return dataclasses.replace(ev, c=_only(ev.c, {"value"}), o=_only(ev.o, {"value"}))
        if ev.t not in self._tables or self._cls.is_state(ev.t):
            return None
        cols, pk = schema.of(ev.t)
        if not cols:
            return ev                                     # таблицы здесь нет — применитель скажет сам
        if self._cls.history_captured(ev.t, guest):
            if ev.op != "I" or ev.k:
                return None                               # история принимается только допиской
            return dataclasses.replace(ev, c=_only(ev.c, set(cols) - pk), o=None)
        cap = set(self._cls.captured_columns(ev.t, cols, guest))
        if not cap or not set(ev.k) <= pk:
            return None
        if ev.op in ("U", "D") and not ev.k:
            return None
        # вставка обязана назвать общую строку целиком; правка и удаление — не назвать местную
        if not self._cls.rows_ok(ev.t, ev.c, partial=ev.op != "I") or not self._cls.rows_ok(ev.t, ev.o, partial=True):
            return None
        return dataclasses.replace(ev, c=_only(ev.c, cap), o=_only(ev.o, cap))


__all__ = ["Admit"]
