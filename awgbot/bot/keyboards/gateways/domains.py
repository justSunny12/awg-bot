"""domains.py — кнопки своих доменов VPN за шлюзом: «убрать» у домена, листание таблицы и «➕» одним рядом под ней.

«убрать» несёт номер домена в полном списке (порядок — `ordered`: сначала «напрямую», затем «в туннель», по алфавиту) и
метку от вида и самого домена: номер один сменит хозяина, стоит списку сдвинуться между показом и нажатием.
"""
from __future__ import annotations

from collections.abc import Iterable
from typing import Final, Protocol, TypeVar

from awgbot.bot.keyboards import common
from awgbot.bot.keyboards.gateways import terms as kb
from awgbot.render.gateways import domains as words
from awgbot.render.gateways import terms

DEL: Final = "own_del"                   # действие «убрать домен»; данные — «<номер>.<метка>»
LIST: Final = "gw_own"                   # имя таблицы у листания; параметр — слот
_ORDER: Final = {"ru": 0, "vpn": 1}


class Listed(Protocol):
    @property
    def kind(self) -> str: ...

    @property
    def domain(self) -> str: ...


T = TypeVar("T", bound=Listed)


def ordered(items: Iterable[T]) -> list[T]:
    return sorted(items, key=lambda i: (_ORDER.get(i.kind, len(_ORDER)), i.domain))


def tag(item: Listed) -> str:
    return common.entry_tag(f"{item.kind} {item.domain}")


def remove(slot: int, n: int, item: Listed) -> str:
    return kb.word(terms.REMOVE, DEL, slot, f"{n}.{tag(item)}")


def removing(val: str) -> tuple[int, str]:
    """Номер и метка из данных «убрать»; не по форме — номер -1: такой записи нет ни в каком списке."""
    at, _, mark = val.partition(".")
    return (int(at) if at.isdigit() else -1), mark


def under(slot: int, cur: int, total: int) -> str:
    """Под таблицей: листание и оба «➕» — одним рядом."""
    return common.turns(LIST, slot, cur, total, kb.at(kb.VPN, slot), (words.ADD_TUNNEL, kb.at(kb.IN_TUNNEL, slot)),
                        (words.ADD_DIRECT, kb.at(kb.IN_DIRECT, slot)))


__all__ = ["DEL", "LIST", "Listed", "ordered", "remove", "removing", "tag", "under"]
