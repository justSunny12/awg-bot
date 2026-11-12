"""
moved.py — часть пакета rsvjrn (см. __init__): метка снимка «журнал гостя
перенесён основой по такой-то номер такой-то эпохи».

Основа, взявшая эпоху после гостя, переносит его правки своим хвостом —
пришедшим `jtail` (journal/tail: отметка `rsv_tail_done`, её `upto`) или
записями его журнала после «вернуть без резерва» (journal/c9: накопитель
`rsv_c9`, его `upto`). Перенесённое — уже решения основы, и в её снимке они
есть, возможно под другими номерами; на диске резерва журнал гостя этой эпохи
ещё лежит. Накопитель снимается завершением переноса раньше, чем журнал уходит
с диска, поэтому оба переноса пишут и свою метку `rsv_gj_moved` (journal/gjdisk):
её снимает только слово резерва, что журнала гостя этой эпохи у него нет.
Различить «уже перенесено» и «ещё нет» по содержимому строк открытие не
может, поэтому основа говорит это меткой в части `jrn` снимка
(`gj_moved`: эпоха и номер) — из той же копии базы, что и снимок: отметки
пишутся транзакцией переноса, и метка всегда о том, что в снимке уже есть. Из
отметок — та, где эпоха больше (при равной — номер): на диске резерва может
лежать журнал гостя последнего эпизода, а отметка прошлого (`rsv_tail_done` не
снимается) с большим номером не должна заслонять нынешнюю.

Открытие (opener) по метке: записи гостя этой эпохи с номером по отмеченный
не берутся — они в снимке; после — его хвост к переносу. Поля нет — открытие
как прежде.
"""
from __future__ import annotations

import json
from typing import Any, Callable

FIELD = "gj_moved"


def _pair(obj: Any, number: str) -> tuple[int, int] | None:
    """(эпоха, номер) из словаря с целыми `e` и `number` (эпоха не меньше нуля, номер больше);
    иначе None."""
    if not isinstance(obj, dict):
        return None
    e, i = obj.get("e"), obj.get(number)
    if type(e) is not int or type(i) is not int:            # bool — тоже int: не метка
        return None
    return (e, i) if e >= 0 and i > 0 else None


def read(state: Callable[[str], Any]) -> dict[str, dict[str, int]]:
    """Метка из копии базы основы (`state` — значение ключа состояния копии, нет его — None):
    `{FIELD: {"e", "i"}}` или пусто (отметок нет, база без них)."""
    got = []
    for key in ("rsv_tail_done", "rsv_c9", "rsv_gj_moved"):
        raw = state(key)
        try:
            obj = json.loads(raw) if isinstance(raw, str) and raw.startswith("{") else None
        except ValueError:
            continue
        pair = _pair(obj, "upto")
        if pair is not None:
            got.append(pair)
    if not got:
        return {}
    e, i = max(got)                                       # эпоха, затем номер
    return {FIELD: {"e": e, "i": i}}


def parse(marks: dict[str, Any]) -> tuple[int, int] | None:
    """Метка из части `jrn` снимка — (эпоха, номер); нет или не того вида — None (как прежде)."""
    return _pair(marks.get(FIELD), "i")
