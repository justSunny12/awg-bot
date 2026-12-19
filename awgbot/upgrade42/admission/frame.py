"""frame.py — чем отвечает допуск: код причины и имена того, что мешает.

Имена — пути, ключи и номера из данных, слова к ним говорит установщик. Значений здесь не бывает; чужое имя печатается
одной строкой и не длиннее `NAME` знаков.
"""
from __future__ import annotations

from typing import Callable, Final, Iterator, Literal, NamedTuple, TypeVar

from ..errors import MoveError, SourceError

# `move` — сборка рядом не удалась; `read` — нужный файл или таблица не читаются: отказ стоит на месте той проверки, которой они понадобились
Code = Literal["version", "role", "moving", "pair", "fw_trial", "update", "restore", "join", "rekey", "generation", "phrase",
               "space", "unknown", "conf", "bot", "table", "iface", "dns_busy", "recovery", "uplink", "cfgtxn", "omv", "read", "move", "verify"]
# не мешает переносу, но сказать надо до подтверждения: шлюз не закончил обновление; из адресов входа по SSH ушли все;
# у юнита обвязки есть дополнение человека
Warned = Literal["slot_update", "ssh_closed", "drop_in"]
NAME: Final = 120
T = TypeVar("T")


def name(raw: str) -> str:
    return "".join(c if c.isprintable() else "?" for c in raw)[:NAME]


class Refusal(NamedTuple):
    code: Code
    what: tuple[str, ...] = ()


class Verdict(NamedTuple):
    """`refusals` — по порядку причин; пусто — перенос можно начинать."""
    refusals: tuple[Refusal, ...]
    warned: tuple[tuple[Warned, tuple[str, ...]], ...] = ()


Check = Callable[[T], Iterator[str]]


def judge(about: T, checks: tuple[tuple[Code, Check[T]], ...]) -> tuple[Refusal, ...]:
    """Все проверки по порядку. Проверка отдаёт имена того, что мешает; не прочитанное называет один раз — первая, кому
    оно понадобилось."""
    out: list[Refusal] = []
    unread: set[str] = set()
    for code, check in checks:
        found: list[str] = []
        try:
            found += check(about)
        except (SourceError, MoveError) as e:
            if e.what not in unread:
                unread.add(e.what)
                out.append(Refusal("read", (name(str(e)),)))
            continue
        if found:
            out.append(Refusal(code, tuple(map(name, found))))
    return tuple(out)
