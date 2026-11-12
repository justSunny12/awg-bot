"""
moments.py — часть пакета rsvjrn (см. __init__): момент решения держателя по
строке и колонке — для правила «позднее решение главнее» перебазирования (rebase).

Подтверждённые события держатель удаляет (`jrn_acked_set`), а хвост второй
стороны приходит позже — к этому времени момент его решения потерян бы. Поэтому
при удалении подтверждённых событий их моменты остаются в `jrn_moments`
(таблица, канонический JSON ключа, колонка → момент последнего решения):

- событие `I`/`U` — момент каждой колонки, которую оно решило: у вставки — все
  колонки `c`, у правки — те, где новое значение не равно прежнему (`c` и `o`
  несут все колонки решений строки, а не только сменённые); записанный позже —
  остаётся, раньше или не сравнить — заменяется (события идут по порядку номеров);
- событие `D` — моменты строки прочь: строки больше нет;
- события без образа строки, операции над счётчиками и `device_traffic` — мимо:
  счётчики спором не судятся.

Момент держателя по строке и колонкам — самый поздний из живых событий
`jrn_events` (номер не дальше `upto`: правки, которые пишет сам перенос, — не
решения держателя) и записей `jrn_moments`. Таблицы нет (база старше неё) —
только живые события. Сравнение — моментами с поясом; строка не разобралась или
пояс есть не у всех — «не сравнить», и решение остаётся держателю.

Правку хвоста, которая легла, захват держателя пишет событием с моментом
записи — моментом переноса. Решение же принято раньше, в момент события хвоста,
и следующая правка другой стороны, сделанная позже него, но раньше переноса,
иначе проиграла бы ему. Поэтому перенос ставит своим событиям момент события
хвоста, которое их породило (`stamp`), но не позже самого переноса: решение не
принято позже, чем его перенесли (часы второй стороны могут спешить), — и дальше
его видят все пути: живые события, `jrn_moments` после подтверждения, вторая
сторона, применившая их.
Моменты по номерам от этого не обязаны расти: читатели здесь берут самый поздний,
а не последний по номеру.
"""
from __future__ import annotations

import json
from datetime import datetime
from typing import Any

TABLE = "jrn_moments"
_OPS = ("I", "U", "D")
_NOT_JUDGED = ("device_traffic",)                     # счётчики и лимит пишет каждая сторона — спором не судятся


def canon(k: dict[str, Any]) -> str:
    """Ключ строки — каноническим JSON (как `Event.row()`): триггеры пишут его без сортировки."""
    return json.dumps(k, ensure_ascii=False, sort_keys=True)


def decided(c: Any, o: Any) -> list[str]:
    """Колонки, которые событие решило: у вставки — все, у правки — сменённые."""
    if not isinstance(c, dict):
        return []
    if not isinstance(o, dict):
        return list(c)
    return [col for col, v in c.items() if col not in o or o[col] != v]


def moment(at: Any) -> datetime | None:
    try:
        return datetime.fromisoformat(str(at))
    except ValueError:
        return None


def _has(conn: Any, name: str = TABLE) -> bool:
    return conn.execute("SELECT 1 FROM main.sqlite_master WHERE type = 'table' AND name = ?",
                        (name,)).fetchone() is not None


def _after(a: Any, b: Any) -> bool | None:
    """a позже b; None — не сравнить (не разобралось, пояс только у одного)."""
    ma, mb = moment(a), moment(b)
    if ma is None or mb is None or (ma.tzinfo is None) != (mb.tzinfo is None):
        return None
    return ma > mb


def keep(conn: Any, upto: int) -> None:
    """Подтверждённые события по `upto` уходят из `jrn_events` — их моменты в `jrn_moments`.
    В транзакции вызывающего, до удаления событий."""
    if not _has(conn):
        return
    rows = conn.execute("SELECT t, op, k, c, o, at FROM main.jrn_events WHERE i <= ? ORDER BY i",
                        (int(upto),)).fetchall()
    for t, op, k, c, o, at in rows:
        if not t or op not in _OPS or t in _NOT_JUDGED:
            continue
        try:
            key = canon(json.loads(k or "{}"))
            cols = decided(json.loads(c) if c else None, json.loads(o) if o else None)
        except ValueError:
            continue
        if op == "D":
            conn.execute(f"DELETE FROM main.{TABLE} WHERE t = ? AND k = ?", (t, key))
            continue
        for col in cols:
            old = conn.execute(f"SELECT at FROM main.{TABLE} WHERE t = ? AND k = ? AND col = ?",
                               (t, key, col)).fetchone()
            if old is not None and _after(old[0], at) is True:
                continue
            conn.execute(f"INSERT OR REPLACE INTO main.{TABLE} (t, k, col, at) VALUES (?, ?, ?, ?)",
                         (t, key, col, str(at or "")))


def top(conn: Any) -> int:
    """Последний номер событий держателя: всё, что запишет следующая правка, — дальше
    (номера не переиспользуются)."""
    row = conn.execute("SELECT MAX(i) FROM main.jrn_events").fetchone()
    return int(row[0]) if row and row[0] is not None else 0


def stamp(conn: Any, after: int, at: Any, now: Any = None) -> None:
    """События держателя после `after` — момент `at` (события хвоста, которое их породило), но не
    позже `now` — момента переноса: решение не может быть принято позже, чем его перенесли. Часы
    второй стороны, спешащие на X, иначе дали бы держателю решение из будущего, и каждая
    настоящая правка держателя по той же колонке в ближайшие X проигрывала бы ему (`keep`
    хранит более поздний момент). Момент события не разобрался или без пояса — как записал
    захват (момент переноса): решение без пояса не сравнилось бы ни с одним решением держателя.
    `now` не назван, не разобрался или без пояса — без предела, как прежде."""
    m = moment(at)
    if m is None or m.tzinfo is None:
        return
    cap = moment(now) if now is not None else None
    if cap is not None and cap.tzinfo is not None and cap < m:
        at = now
    conn.execute("UPDATE main.jrn_events SET at = ? WHERE i > ?", (str(at), int(after)))


def clear(conn: Any) -> None:
    """Захват выключен — моменты прочь вместе с событиями."""
    if _has(conn):
        conn.execute(f"DELETE FROM main.{TABLE}")


class Holder:
    """Моменты держателя одного переноса: события по `upto` (номер до начала переноса) и
    `jrn_moments`; живые события таблицы читаются один раз."""

    def __init__(self, conn: Any, upto: int):
        self.conn = conn
        self.upto = int(upto)
        self.table = _has(conn)
        self._live: dict[str, list[tuple[dict[str, Any], list[str], str]]] = {}

    @classmethod
    def at_start(cls, conn: Any) -> "Holder":
        """В транзакции переноса до первой его правки: решения держателя — события по последнему
        номеру сейчас (номера не переиспользуются: всё, что запишет перенос, — дальше)."""
        if not _has(conn, "jrn_events"):
            return cls(conn, 0)
        row = conn.execute("SELECT MAX(i) FROM main.jrn_events").fetchone()
        return cls(conn, int(row[0]) if row and row[0] is not None else 0)

    def _rows(self, t: str) -> list[tuple[dict[str, Any], list[str], str]]:
        got = self._live.get(t)
        if got is None:
            got = []
            rows = self.conn.execute("SELECT k, c, o, at FROM main.jrn_events WHERE t = ? AND i <= ? "
                                     "AND op IN ('I', 'U')", (t, self.upto)).fetchall() if self.upto > 0 else []
            for k, c, o, at in rows:
                try:
                    key = json.loads(k or "{}")
                    cols = decided(json.loads(c) if c else None, json.loads(o) if o else None)
                except ValueError:
                    continue
                got.append((key, cols, str(at or "")))
            self._live[t] = got
        return got

    def moments(self, t: str, k: dict[str, Any], cols: tuple[str, ...] | list[str]) -> list[str]:
        """Моменты решений держателя по строке (ключ — в номерах держателя) и любой из колонок."""
        out = [at for key, c, at in self._rows(t) if key == k and any(col in c for col in cols)]
        if self.table and cols:
            marks = ", ".join("?" for _ in cols)
            out += [str(r[0] or "") for r in self.conn.execute(
                f"SELECT at FROM main.{TABLE} WHERE t = ? AND k = ? AND col IN ({marks})", (t, canon(k), *cols))]
        return out

    def tail_later(self, tail_at: str, t: str, k: dict[str, Any], cols: tuple[str, ...] | list[str]) -> bool:
        """Правка хвоста строго позже последнего решения держателя по этим колонкам. Решения
        держателя неизвестны, моменты равны или не сравнить — нет: остаётся держатель."""
        seen = self.moments(t, k, cols)
        if not seen:
            return False
        return all(_after(tail_at, at) is True for at in seen)
