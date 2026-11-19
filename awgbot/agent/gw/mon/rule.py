"""rule.py — правило «что считается проблемой» и состав проверок для серий тревог.

Проблема — проверка, по которой человеку есть что делать: не прошла (`ok is False`) и не перевыставится сама
(`heal` — жёлтая: «🚑 Восстановить» по ней человек нажал бы зря), либо проверить нечем (`ok is None`) вне тихих
групп (`QUIET_UNKNOWN`: SMB, свои списки и SSH ждут синхронизации — это ожидание, а не поломка) и не в ожидании
первого такта. Выключенная функция (`off`) строкой на экран не идёт и в счёт не входит.

Серии тревог берут только непрошедшие (`ok is False`): «не проверено» — не отказ. Обвязка — без мягких групп
(своя серия либо без серии) и без выхода наружу: у него своя серия, иначе одна беда приходила бы двумя
сообщениями (у шлюза без бота — двумя письмами).
"""
from __future__ import annotations

from typing import Final, Iterable

from awgbot.agent.gw.mon.model import QUIET_UNKNOWN, SOFT_GROUPS, Check

ALERT_CHECKS: Final = 3                          # проверок в тревоге серии — не больше


def problem(c: Check) -> bool:
    if c.off or c.heal:
        return False
    if c.ok is False:
        return True
    if c.ok is None:
        return c.group not in QUIET_UNKNOWN and not (c.note is not None and c.note.code == "first_tick")
    return False


def problems(checks: Iterable[Check]) -> int:
    return sum(1 for c in checks if problem(c))


def plumbing_broken(checks: Iterable[Check]) -> list[Check]:
    return [c for c in checks if c.ok is False and c.group not in SOFT_GROUPS and c.code != "egress"]


def lan_broken(checks: Iterable[Check]) -> list[Check]:
    return [c for c in checks if c.ok is False and c.group == "lan"]


def check_field(c: Check) -> dict[str, object]:
    """Проверка в поле события (вид `gw_check`): код, код пояснения, имена через запятую — данные хоста, число."""
    out: dict[str, object] = {"code": c.code}
    if c.note is not None:
        out["note"] = c.note.code
        if c.note.names:
            out["names"] = ", ".join(c.note.names)
        if c.note.number is not None:
            out["number"] = c.note.number
    return out


__all__ = ["ALERT_CHECKS", "check_field", "lan_broken", "plumbing_broken", "problem", "problems"]
