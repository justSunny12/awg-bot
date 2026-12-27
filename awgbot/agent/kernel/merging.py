"""merging.py — слияние восстанавливаемой копии с живой базой вне процесса агента: что получает шаг модуля,
правила ключей состояния по реестру и порядок шагов.

Обе базы — в схеме кода. Результат пишется в файловую копию основы: на той же линии основа — живая база, на
другой — база копии; вторая база (`Merging.other`) только читается. Ключи состояния сливает одно место — читатель
правил реестра (поле `backup` записи ключа, правило семейства `stateprefix` выше правила записи): у модулей
нет своих перечней «что из копии, что живое». Таблицы модулей сливают их владельцы шагом `Built.merge` в
порядке слоёв роли; номера перенесённых строк нижний кладёт в журнал `Ids`, верхний читает. О плане
восстановления ядро не знает: судьбу слотов из плана выводит модуль копий.

Шаги идут после читателя ключей: владелец уточняет ключ, который правило реестра выразить не может.
Шаги разложены по фазам (`MergePhase`), фаза идёт у всех модулей, прежде чем начнётся следующая:
- `first` — уходят строки, которые шаг нижнего соседа иначе застал бы и сказал о них верхнему владельцу
  (уход записи устройства под строкой слота копии — «слот снят»);
- `main` — таблицы модулей;
- `last` — то, что строится по готовым таблицам чужих модулей: так владелец берёт итог, а не повторяет
  у себя чужое правило (пиры конфига основного интерфейса — по таблице устройств после снятий слотов).
Всё — одной транзакцией вызывающего (`run` открывает уровень, вызывающий может продолжить ту же
транзакцией над ним): отказ любого шага — результата нет.
"""
from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass, field
from typing import Final, Iterable, Literal, Mapping, Sequence, get_args

from awgbot.proto import owners

from .db import Kernel
from .errors import KernelError
from .wholedb import Ro
from .wiring import Built

Fate = Literal["live", "copy", "gone"]            # слот N: текущий, встаёт из копии, снят
Kind = Literal["participant", "profile", "device"]
Side = Literal["copy", "live"]                    # чей номер: строки копии или живой базы
MergePhase = Literal["first", "main", "last"]     # фазы шагов модулей — в этом порядке

KEEP: Final = "base"                              # исход правила ключа: значение основы остаётся
TAKE: Final = "other"                             # значение второй базы (нет там ключа — ключ прочь)
DROP: Final = "drop"                              # ключ прочь


class MergeError(KernelError):
    """Слияние не сложилось: шаг модуля не может без того, чего нет (номера перенесённой строки), или файл
    раскладки назван дважды. Результата нет."""

    why = "merge"
    detail: str = ""                                  # машинное слово причины для человека (`render/restore`); пусто — нет


class LiveSettings(MergeError):
    """Живой файл настроек `name` не разбирается: факты этого хоста из него не взять."""

    def __init__(self, name: str) -> None:
        super().__init__(f"живой файл настроек {name} не разбирается — почини его и повтори")
        self.detail = f"settings {name}"


@dataclass(frozen=True)
class Lost:
    """Устройство копии не встало: его адрес занят устройством шлюза."""
    device: str
    profile: str
    profile_id: int
    address: str


class Ids:
    """Перенумерация: строка стороны `side` с номером `old` стала строкой результата `new`; `born` — заведена
    слиянием."""

    def __init__(self) -> None:
        self._map: dict[tuple[str, str], dict[int, tuple[int, bool]]] = {}

    def put(self, kind: Kind, side: Side, old: int, new: int, *, born: bool = False) -> None:
        got = self._map.setdefault((kind, side), {})
        if old in got and got[old][0] != new:
            raise MergeError(f"перенумерация {kind}/{side}: {old} уже стал {got[old][0]}, а не {new}")
        got[old] = (new, born)

    def get(self, kind: Kind, side: Side, old: int) -> int | None:
        got = self._map.get((kind, side), {}).get(old)
        return None if got is None else got[0]

    def pairs(self, kind: Kind, side: Side, *, born: bool | None = None) -> list[tuple[int, int]]:
        got = self._map.get((kind, side), {})
        return sorted((old, new) for old, (new, b) in got.items() if born is None or b == born)


@dataclass
class Merging:
    """Что получает шаг слияния модуля сверх своего хранилища над результатом и договоров нижних соседей."""
    same: bool                        # та же линия: основа — живая
    other: Ro | None                  # вторая база; на другой линии не читается — None
    fates: Mapping[int, Fate]         # по номеру слота
    replaced: frozenset[int]          # записи устройств копии на местах текущих слотов (замещает перенос)
    copy: Mapping[str, bytes]         # файлы копии под именами архива (`agent/…`, `awg/…`, `root/…`, `bot/…`)
    ids: Ids = field(default_factory=Ids)
    lost: list[Lost] = field(default_factory=list)
    files: dict[str, bytes] = field(default_factory=dict)

    def put(self, name: str, data: bytes) -> None:
        """Файл раскладки результата под именем архива; второй раз то же имя — отказ: два владельца одного
        файла молча затёрли бы друг друга."""
        if name in self.files:
            raise MergeError(f"файл раскладки {name} назван дважды")
        self.files[name] = bytes(data)


# ── читатель правил ключей состояния ─────────────────────────────────────────

def _slot_of(form: str, key: str) -> int | None:
    """Номер слота из ключа по его форме (`N` — номер)."""
    body = form[:-1] if form.endswith("*") else form
    pattern = "".join("([0-9]+)" if ch == "N" else re.escape(ch) for ch in body) + (".*" if form.endswith("*") else "")
    got = re.fullmatch(pattern, key)
    return int(got.group(1)) if got is not None and got.groups() else None


def rule(reg: owners.Registry, table: str, key: str) -> tuple[str, int | None]:
    """Правило копии ключа и номер слота: правило семейства, если ключ в нём, иначе записи ключа в своей
    таблице; записи в этой таблице нет — `line` (значение основы): семейство судит только ключи, которые
    таблица держит. Номер слота — у ключа формы с `N` под правилом записи `slot`, и под правилом семейства
    тоже: снятый слот уносит и ключи семейств (`decide`)."""
    rec = reg.find_state(key, table=table)
    if rec is None:
        return "line", None
    slot = _slot_of(rec.form, key) if rec.backup == "slot" else None
    family = [p for p in reg.prefixes if key.startswith(p.name)]
    if family:
        return max(family, key=lambda p: len(p.name)).backup, slot
    return rec.backup, slot


def decide(backup: str, slot: int | None, m: Merging, other_has_phrase: bool) -> str:
    """Исход правила ключа на линии `m`: `KEEP`, `TAKE` или `DROP`. Слот, снятый после копии, на другой линии
    уносит свои ключи (основа там — копия, а слота больше нет), кроме семейств `current`: они на читаемой
    другой линии целиком — из живой базы при любой судьбе слота (как 4.2.0: снятый слот забывался, затем
    семейство бралось из текущей заново); на той же линии основа — живая база, где слот уже снят своим
    владельцем, и она остаётся."""
    readable = m.other is not None
    fate = m.fates.get(slot) if slot is not None else None
    if fate == "gone":
        if m.same:
            return KEEP
        return TAKE if backup == "current" and readable else DROP
    if backup == "reset":
        return DROP
    if backup == "copy":
        return TAKE if m.same and readable else KEEP
    if backup == "current":
        return TAKE if not m.same and readable else KEEP
    if backup == "phrase":
        return TAKE if not m.same and readable and other_has_phrase else KEEP
    if backup == "slot":
        if not readable:
            return KEEP
        if m.same:
            return TAKE if fate == "copy" else KEEP
        return TAKE if fate == "live" else KEEP
    return KEEP                                   # line, out


def _rows(con: sqlite3.Connection | Ro, tables: Iterable[str]) -> dict[tuple[str, str], tuple[str, str]]:
    if isinstance(con, Ro):
        return {(t, k): (v, at) for t, k, v, at in con.state_items()}
    have = {str(r[0]) for r in con.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    out: dict[tuple[str, str], tuple[str, str]] = {}
    for t in tables:
        if t in have:
            for k, v, at in con.execute(f"SELECT key, value, updated_at FROM {t}"):
                out[(t, str(k))] = (str(v), str(at))
    return out


def keys(con: sqlite3.Connection, m: Merging, reg: owners.Registry | None = None) -> None:
    """Ключи состояния результата по правилам реестра: пишет только результат (`con` — его соединение в
    транзакции вызывающего)."""
    reg = reg if reg is not None else owners.load()
    tables = [r.name for r in reg.of_kind("state")]
    here = _rows(con, tables)
    there = _rows(m.other, tables) if m.other is not None else {}
    phrase = any(v for (t, k), (v, _at) in there.items()
                 if (rec := reg.find_state(k, table=t)) is not None and rec.backup == "phrase")
    for table, key in sorted(set(here) | set(there)):
        backup, slot = rule(reg, table, key)
        verdict = decide(backup, slot, m, phrase)
        if verdict == KEEP:
            continue
        got = there.get((table, key)) if verdict == TAKE else None
        if got is None:
            con.execute(f"DELETE FROM {table} WHERE key = ?", (key,))
        elif here.get((table, key)) != got:
            con.execute(f"INSERT INTO {table} (key, value, updated_at) VALUES (?, ?, ?) ON CONFLICT(key) DO UPDATE "
                        "SET value = excluded.value, updated_at = excluded.updated_at", (key, *got))


def run(kernel: Kernel, modules: Sequence[Built[object]], m: Merging) -> None:
    """Слияние одной транзакцией (`tx(immediate=True)`; внутри транзакции вызывающего — её уровнем): читатель
    ключей, затем фазы шагов по порядку, в каждой — модули в порядке слоёв роли (`modules` — как их собрала
    функция роли). Отказ шага — откат всего."""
    with kernel.tx(immediate=True):
        keys(kernel.conn(), m)
        for phase in get_args(MergePhase):
            for built in modules:
                step = built.merge.get(phase)
                if step is not None:
                    step(m)


__all__ = ["DROP", "Fate", "Ids", "KEEP", "Kind", "LiveSettings", "Lost", "MergeError", "MergePhase", "Merging", "Side", "TAKE",
           "decide", "keys", "rule", "run"]
