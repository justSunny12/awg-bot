"""moments.py — момент решения держателя по строке и колонке: правило «позднее решение главнее» при переносе
хвоста второй стороны.

Подтверждённые события держатель удаляет (`acked_put`), а хвост второй стороны приходит позже — к этому времени
момент его решения был бы потерян. Поэтому при удалении подтверждённых событий их моменты остаются в
`jrn_moments` (таблица, канонический JSON ключа, колонка → момент последнего решения):

- событие `I`/`U` — момент каждой колонки, которую оно решило: у вставки — все колонки `c`, у правки — те, где
  новое значение не равно прежнему (`c` и `o` несут все колонки решений строки, а не только сменённые); записанный
  позже — остаётся, раньше или не сравнить — заменяется (события идут по порядку номеров);
- событие `D` — моменты строки прочь: строки больше нет;
- события без образа строки, операции над счётчиками и таблицы с портом счётчиков (`counter` реестра: их строки
  пишет каждая сторона, лимит — вместе с ними) — мимо: счётчики спором не судятся.

Момент держателя по строке и колонкам — самый поздний из живых событий (номер не дальше `upto`: правки, которые
пишет сам перенос, — не решения держателя) и записей `jrn_moments`. Сравнение — моментами с поясом; строка не
разобралась или пояс есть не у всех — «не сравнить», и решение остаётся держателю.

Правку хвоста, которая легла, захват держателя пишет событием с моментом записи — моментом переноса. Решение же
принято раньше, в момент события хвоста, и следующая правка другой стороны, сделанная позже него, но раньше
переноса, иначе проиграла бы ему. Поэтому перенос ставит своим событиям момент события хвоста, которое их
породило (`stamp`), но не позже самого переноса: решение не принято позже, чем его перенесли (часы второй стороны
могут спешить). Моменты по номерам от этого не обязаны расти: читатели берут самый поздний, а не последний по
номеру.
"""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime
from typing import Final

from awgbot.agent.reserve.journal.store.image import key_image
from awgbot.agent.reserve.journal.store.schema import EVENTS, MOMENTS

_OPS: Final = ("I", "U", "D")

Key = dict[str, object]


def decided(c: object, o: object) -> list[str]:
    """Колонки, которые событие решило: у вставки — все, у правки — сменённые."""
    if not isinstance(c, dict):
        return []
    if not isinstance(o, dict):
        return [str(col) for col in c]
    return [str(col) for col, v in c.items() if col not in o or o[col] != v]


def moment(at: object) -> datetime | None:
    try:
        return datetime.fromisoformat(str(at))
    except ValueError:
        return None


def after(a: object, b: object) -> bool | None:
    """`a` позже `b`; `None` — не сравнить (не разобралось, пояс только у одного)."""
    ma, mb = moment(a), moment(b)
    if ma is None or mb is None or (ma.tzinfo is None) != (mb.tzinfo is None):
        return None
    return ma > mb


def _loads(raw: object) -> object:
    return json.loads(str(raw)) if raw else None


def keep(cur: sqlite3.Cursor, upto: int, counted: frozenset[str]) -> None:
    """Подтверждённые события по `upto` уходят из таблицы событий — их моменты сюда (`counted` — таблицы с портом
    счётчиков, мимо). В транзакции вызывающего, до удаления событий."""
    rows = cur.execute(f"SELECT t, op, k, c, o, at FROM {EVENTS} WHERE i <= ? ORDER BY i", (int(upto),)).fetchall()
    for t, op, k, c, o, at in rows:
        if not t or op not in _OPS or t in counted:
            continue
        try:
            raw_key = _loads(k)
            cols = decided(_loads(c), _loads(o))
        except ValueError:
            continue
        if not isinstance(raw_key, dict):
            continue
        key = key_image(raw_key)
        if op == "D":
            cur.execute(f"DELETE FROM {MOMENTS} WHERE t = ? AND k = ?", (t, key))
            continue
        for col in cols:
            old = cur.execute(f"SELECT at FROM {MOMENTS} WHERE t = ? AND k = ? AND col = ?", (t, key, col)).fetchone()
            if old is not None and after(old[0], at) is True:
                continue
            cur.execute(f"INSERT OR REPLACE INTO {MOMENTS} (t, k, col, at) VALUES (?, ?, ?, ?)",
                        (t, key, col, str(at or "")))


def clear(cur: sqlite3.Cursor) -> None:
    """Захват выключен — моменты прочь вместе с событиями."""
    cur.execute(f"DELETE FROM {MOMENTS}")


def top(con: sqlite3.Cursor | sqlite3.Connection) -> int:
    """Последний номер событий держателя в таблице: всё, что запишет следующая правка, — дальше."""
    got = con.execute(f"SELECT MAX(i) FROM {EVENTS}").fetchone()
    return int(got[0]) if got is not None and got[0] is not None else 0


def stamp(cur: sqlite3.Cursor, since: int, at: str, now: str | None = None) -> None:
    """События держателя после `since` — момент `at` (события хвоста, которое их породило), но не позже `now` —
    момента переноса: часы второй стороны, спешащие на X, иначе дали бы держателю решение из будущего, и каждая
    настоящая правка держателя по той же колонке в ближайшие X проигрывала бы ему. Момент события не разобрался
    или без пояса — как записал захват (момент переноса). `now` не назван, не разобрался или без пояса — без
    предела."""
    m = moment(at)
    if m is None or m.tzinfo is None:
        return
    cap = moment(now) if now is not None else None
    if now is not None and cap is not None and cap.tzinfo is not None and cap < m:
        at = now
    cur.execute(f"UPDATE {EVENTS} SET at = ? WHERE i > ?", (str(at), int(since)))


class Holder:
    """Моменты держателя одного переноса: события по `upto` (номер до начала переноса) и `jrn_moments`; живые
    события таблицы читаются один раз."""

    def __init__(self, cur: sqlite3.Cursor, upto: int) -> None:
        self.cur: Final = cur
        self.upto: Final = int(upto)
        self._live: dict[str, list[tuple[Key, list[str], str]]] = {}

    @classmethod
    def at_start(cls, cur: sqlite3.Cursor) -> Holder:
        """В транзакции переноса до первой его правки: решения держателя — события по последнему номеру сейчас
        (номера не переиспользуются: всё, что запишет перенос, — дальше)."""
        return cls(cur, top(cur))

    def _rows(self, t: str) -> list[tuple[Key, list[str], str]]:
        got = self._live.get(t)
        if got is None:
            got = []
            rows = self.cur.execute(f"SELECT k, c, o, at FROM {EVENTS} WHERE t = ? AND i <= ? AND op IN ('I', 'U')",
                                    (t, self.upto)).fetchall() if self.upto > 0 else []
            for k, c, o, at in rows:
                try:
                    key = _loads(k)
                    cols = decided(_loads(c), _loads(o))
                except ValueError:
                    continue
                if isinstance(key, dict):
                    got.append(({str(n): v for n, v in key.items()}, cols, str(at or "")))
            self._live[t] = got
        return got

    def moments(self, t: str, k: Key, cols: tuple[str, ...] | list[str]) -> list[str]:
        """Моменты решений держателя по строке (ключ — в номерах держателя) и любой из колонок."""
        out = [at for key, c, at in self._rows(t) if key == k and any(col in c for col in cols)]
        if cols:
            marks = ", ".join("?" for _ in cols)
            out += [str(r[0] or "") for r in self.cur.execute(
                f"SELECT at FROM {MOMENTS} WHERE t = ? AND k = ? AND col IN ({marks})",
                (t, key_image(k), *cols)).fetchall()]
        return out

    def tail_later(self, tail_at: str, t: str, k: Key, cols: tuple[str, ...] | list[str]) -> bool:
        """Правка хвоста строго позже последнего решения держателя по этим колонкам. Решения держателя неизвестны,
        моменты равны или не сравнить — нет: остаётся держатель."""
        seen = self.moments(t, k, cols)
        if not seen:
            return False
        return all(after(tail_at, at) is True for at in seen)


__all__ = ["Holder", "after", "clear", "decided", "keep", "moment", "stamp", "top"]
