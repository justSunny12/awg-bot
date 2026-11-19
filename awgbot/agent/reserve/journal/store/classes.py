"""classes.py — классы данных базы для журнала: что держатель захватывает событием и что следующему запрещено.

Всё — из реестра владения, переданного сборке (`[db.*].jrn`, `rows`, `trim`, `tail`; ключи состояния `[state.*]`
с `jrn = "решение"`); своих перечней таблиц и колонок здесь нет. У каждой таблицы и колонки один класс:

  решение   пишет только держатель эпохи (профили, устройства, сроки, паузы, квоты, приглашения)
  маска     решение, побитное (причины блокировки)
  секрет    решение, которое от основы к резерву не едет (закрытый ключ)
  счётчик   измерение: пишет каждая сторона (трафик, рукопожатие)
  история   журнал изменений: дописка вместе с решением, чистка по сроку — своя
  хост      данные хоста основы (слоты шлюзов)
  местное   только этого хоста

Запрет у следующего стоит на решениях, масках и секретах; история пишется только в одной транзакции с решением
(отказ решения откатывает и её), чистка по сроку следующему разрешена.
"""
from __future__ import annotations

from typing import Final, Mapping

from awgbot.proto.owners import Registry

DECISION: Final = "решение"
MASK: Final = "маска"
SECRET: Final = "секрет"
COUNTER: Final = "счётчик"
HISTORY: Final = "история"
HOST: Final = "хост"
LOCAL: Final = "местное"

DENIED: Final = (DECISION, MASK, SECRET)


def qname(name: str) -> str:
    """Имя таблицы или колонки в кавычках SQL (одно правило на триггеры, применение и перенос)."""
    return '"' + name.replace('"', '""') + '"'


def lit(value: str) -> str:
    """Строковый литерал SQL."""
    return "'" + value.replace("'", "''") + "'"


class Classes:
    """Классы журнала таблиц и ключей состояния одного реестра."""

    def __init__(self, registry: Registry) -> None:
        self._spec: dict[str, str | dict[str, str]] = {}
        self._rows: dict[str, Mapping[str, tuple[str, ...]]] = {}
        self._trim: dict[str, frozenset[str]] = {}
        self._tail: dict[str, bool] = {}
        counted: set[str] = set()
        for rec in registry.of_kind("db"):
            jrn = rec.data.get("jrn")
            if jrn is None:
                continue
            self._spec[rec.name] = {str(c): str(k) for c, k in jrn.items()} if isinstance(jrn, Mapping) else str(jrn)
            if rec.rows:
                self._rows[rec.name] = dict(rec.rows)
            if rec.facts.trim:
                self._trim[rec.name] = frozenset(rec.facts.trim)
            self._tail[rec.name] = rec.facts.tail
            if rec.facts.counter:
                counted.add(rec.name)
        self._counted: Final = frozenset(counted)
        state: list[tuple[str, tuple[str, ...]]] = []
        for rec in registry.of_kind("state"):
            keys = [k for k in registry.state if k.table == rec.name and k.jrn == DECISION and not k.retired]
            masked = [k.form for k in keys if not k.exact]
            if masked:
                # условие триггера — перечень точных ключей: форма с маской молча осталась бы без запрета
                raise ValueError(f"{rec.name}: ключ-решение с маской {masked[0]!r} — журнал сторожит только точные")
            if keys:
                state.append((rec.name, tuple(k.form for k in keys)))
        self._state: Final = tuple(state)
        self._state_names: Final = frozenset(rec.name for rec in registry.of_kind("state"))

    # ── классы ───────────────────────────────────────────────────────────────
    def tables(self) -> tuple[str, ...]:
        """Таблицы базы с классом журнала, по порядку реестра."""
        return tuple(self._spec)

    def class_of(self, table: str, column: str) -> str | None:
        """Класс колонки; `None` — таблицы или колонки в реестре нет."""
        spec = self._spec.get(table)
        if spec is None:
            return None
        if isinstance(spec, str):
            return spec
        return spec.get(column) or spec.get("*")

    def denied_columns(self, table: str, columns: list[str]) -> list[str]:
        """Колонки таблицы, запись которых следующему запрещена (по порядку схемы)."""
        return [c for c in columns if self.class_of(table, c) in DENIED]

    def captured_columns(self, table: str, columns: list[str], guest: bool) -> list[str]:
        """Колонки, которые держатель пишет событием: решения и маски; секреты — только у гостя (от основы к
        резерву закрытые ключи не едут); данные хоста основы — только у основы (гостю они нужны, основе от гостя
        — нет), без обрезанных (`trim` — те же, что режет реплика). Обрезка касается только данных хоста:
        секрет, который реплика обнуляет, от гостя к основе едет событием."""
        want = (DECISION, MASK, SECRET) if guest else (DECISION, MASK, HOST)
        trimmed = self._trim.get(table, frozenset())
        out: list[str] = []
        for c in columns:
            cls = self.class_of(table, c)
            if cls in want and not (cls == HOST and c in trimmed):
                out.append(c)
        return out

    def history_captured(self, table: str, guest: bool) -> bool:
        """История едет только от гостя к основе (дописками)."""
        return guest and self._spec.get(table) == HISTORY

    def of_class(self, kind: str) -> dict[str, tuple[str, ...]]:
        """Таблица → колонки класса (только смешанные таблицы, где он назван): маски — побитно при переносе,
        секреты — пусто в событии значит «не трогать»."""
        return {t: tuple(c for c, k in spec.items() if k == kind) for t, spec in self._spec.items()
                if isinstance(spec, dict) and kind in spec.values()}

    def counted(self) -> frozenset[str]:
        """Таблицы с портом счётчиков (`counter`): их строки пишет каждая сторона — спором не судятся."""
        return self._counted

    def tail(self, table: str) -> bool:
        """Идёт ли таблица в хвост старой эпохи (`tail = false` — нет: данные хоста, архивы месяца)."""
        return self._tail.get(table, True)

    # ── строки, общие для пары ───────────────────────────────────────────────
    def rows_sql(self, table: str, side: str = "") -> str:
        """Условие общей строки текстом SQL (`side` — `NEW`, `OLD` или имя таблицы впереди колонки); пусто —
        общие все строки. Имена и значения проверены по форме реестром."""
        cond = self._rows.get(table)
        if not cond:
            return ""
        dot = f"{side}." if side else ""
        return " AND ".join(f"{dot}{qname(col)} IN (" + ", ".join(lit(v) for v in values) + ")"
                            for col, values in cond.items())

    def rows_ok(self, table: str, values: Mapping[str, object] | None, *, partial: bool = False) -> bool:
        """Строка с такими значениями — общая. `partial` — образ неполный: судить по колонкам, которые в нём есть."""
        cond = self._rows.get(table)
        if not cond:
            return True
        have = values or {}
        return all((partial and col not in have) or have.get(col) in allowed for col, allowed in cond.items())

    # ── ключи состояния ──────────────────────────────────────────────────────
    def state_decisions(self) -> tuple[tuple[str, tuple[str, ...]], ...]:
        """Таблицы состояния с ключами-решениями: (таблица, ключи) по порядку реестра."""
        return self._state

    def is_state(self, table: str) -> bool:
        return table in self._state_names


__all__ = ["COUNTER", "Classes", "DECISION", "DENIED", "HISTORY", "HOST", "LOCAL", "MASK", "SECRET", "lit", "qname"]
