"""rule.py — правило «что считается проблемой» и состав проверок для серий тревог.

Проблема — проверка, по которой человеку есть что делать: не прошла (`ok is False`) и не перевыставится сама
(`heal` — жёлтая: «🚑 Восстановить» по ней человек нажал бы зря), либо проверить нечем (`ok is None`) вне тихих
групп (`QUIET_UNKNOWN`: SMB, свои списки и SSH ждут синхронизации — это ожидание, а не поломка) и не в ожидании
первого такта или адреса (`pending` группы `lan`: резолвер запущен, а адреса шлюза в локальной сети на хосте нет —
займёт его сам, как только адрес появится). Выключенная функция (`off`) строкой на экран не идёт и в счёт не входит.

Серии тревог берут только непрошедшие (`ok is False`): «не проверено» — не отказ. Обвязка — без мягких групп
(своя серия либо без серии) и без выхода наружу: у него своя серия, иначе одна беда приходила бы двумя
сообщениями (у шлюза без бота — двумя письмами). Но и не норма: если по группе этого такта ничего не узнано (все
её проверки — «не проверено», служба хоста молчит), замера нет — серия стоит (`measured`), а не идёт к отбою.
Статика из кэша процесса (модуль AWG в ядрах, `STATIC_CODES`) замером этого такта не считается: она узнана
когда-то раньше. Пустая группа (VPN-транзит выключен) — норма, как прежде.
"""
from __future__ import annotations

from typing import Final, Iterable, Sequence

from awgbot.agent.gw.model import Check
from awgbot.agent.gw.mon.model import QUIET_UNKNOWN, SOFT_GROUPS

ALERT_CHECKS: Final = 3                          # проверок в тревоге серии — не больше
STATIC_CODES: Final[frozenset[str]] = frozenset({"module"})   # из кэша статики — не замер этого такта


def problem(c: Check) -> bool:
    if c.off or c.heal:
        return False
    if c.ok is False:
        return True
    if c.ok is None:
        return c.group not in QUIET_UNKNOWN and not waiting(c)
    return False


def waiting(c: Check) -> bool:
    """Проверка ждёт, а не сломана: первого такта счётчиков или адреса для резолвера (`pending` группы `lan`)."""
    if c.note is None:
        return False
    return c.note.code == "first_tick" or (c.group == "lan" and c.note.code == "pending")


def problems(checks: Iterable[Check]) -> int:
    return sum(1 for c in checks if problem(c))


def plumbing_group(checks: Iterable[Check]) -> list[Check]:
    return [c for c in checks if c.group not in SOFT_GROUPS and c.code != "egress"]


def lan_group(checks: Iterable[Check]) -> list[Check]:
    return [c for c in checks if c.group == "lan"]


def plumbing_broken(checks: Iterable[Check]) -> list[Check]:
    return [c for c in plumbing_group(checks) if c.ok is False]


def lan_broken(checks: Iterable[Check]) -> list[Check]:
    return [c for c in lan_group(checks) if c.ok is False]


def measured(group: Sequence[Check]) -> bool | None:
    """Замер группы для серии: есть непрошедшая — плохо; группа непуста, а ни одна проверка этого такта не узнана —
    `None` (замера нет, серия стоит); иначе — норма."""
    if any(c.ok is False for c in group):
        return True
    live = [c for c in group if c.code not in STATIC_CODES]
    if live and all(c.ok is None for c in live):
        return None
    return False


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


__all__ = ["ALERT_CHECKS", "STATIC_CODES", "check_field", "lan_broken", "lan_group", "measured", "plumbing_broken",
           "plumbing_group", "problem", "problems", "waiting"]
