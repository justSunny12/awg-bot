"""point.py — точка ключа кворума шлюза: поколение, отпечаток многочлена, точка прежнего поколения.

Поколение точки — номер `q_gen` и отпечаток многочлена `qf`: после восстановления основы из копии номера идут заново;
отпечатка нет у одной из записей — по номеру. Точка прежнего многочлена живёт до следующей смены: второй сервер
получает свои точки только по живому линку, документ шлюзу приходит раньше — кандидат в этом окне просит точку своего
(прежнего) поколения.
"""
from __future__ import annotations

import re
from typing import Final

from awgbot.agent.gw.reserve.records import Point

_PRINT: Final = re.compile(r"[0-9a-f]{16}")


def print_of(v: object) -> str:
    """Отпечаток: 16 знаков hex — он, иначе пусто."""
    s = str(v or "").lower()
    return s if _PRINT.fullmatch(s) else ""


def same_q(a: Point, q_gen: int, qf: str) -> bool:
    """Точка того же многочлена: номер совпал, и отпечатки, если они есть у обеих, тоже."""
    if int(a.q_gen) != int(q_gen):
        return False
    fa, fb = print_of(a.qf), print_of(qf)
    return not (fa and fb) or fa == fb


def prev_of(cur: Point | None, cur_prev: Point | None, new: Point) -> Point | None:
    """Точка прежнего многочлена после смены поколения; держится одно прежнее; без точки (голосование выключено) —
    и прежней нет."""
    if not new.y:
        return None
    if cur is not None and cur.y and not same_q(cur, new.q_gen, new.qf):
        return cur
    if cur_prev is not None and cur_prev.y and not same_q(cur_prev, new.q_gen, new.qf):
        return cur_prev
    return None


def of_gen(point: Point, prev: Point | None, q_gen: int, qf: str) -> Point:
    """Точка того поколения, которое просит кандидат: текущая или прежняя; иначе текущая (отказ по несовпадению)."""
    if not same_q(point, q_gen, qf) and prev is not None and prev.y and same_q(prev, q_gen, qf):
        return prev
    return point


__all__ = ["of_gen", "prev_of", "print_of", "same_q"]
