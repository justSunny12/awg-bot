"""types.py — словарь типов провода.

В сигнатурах `Api` и в моделях допустимы: `int`, `str`, `bool`, `None`;
`Literal[…]`, `StrEnum`; `tuple[T, ...]`, `list[T]`, `dict[str, T]`;
`T | None`; замороженный dataclass из допустимых; псевдонимы ниже (форма
проверяется кодеком); пределы — `Annotated[T, Max(n)]`, `Annotated[T, Min(n)]`.
`float`, `datetime`, `bytes`, `Any`, `object` запрещены: деньги и байты —
целые, моменты — строкой, двоичное — дескриптором (`Fd`: по проводу идёт его
номер среди приложенных к сообщению, сам дескриптор — рядом, `SCM_RIGHTS`).
"""
from __future__ import annotations

import base64
import binascii
import ipaddress
import re
from dataclasses import dataclass
from datetime import datetime
from typing import Callable, Final, Generic, NewType, TypeVar

Moment = NewType("Moment", str)      # ISO 8601 со смещением: «2026-11-05T14:05:00+03:00»
Bytes = NewType("Bytes", int)        # число байт, ≥ 0
Addr4 = NewType("Addr4", str)        # IPv4-адрес
Net4 = NewType("Net4", str)          # IPv4-сеть в записи CIDR, без битов хоста
Port = NewType("Port", int)          # 1…65535
WgKey = NewType("WgKey", str)        # ключ WireGuard: base64 от 32 байт
IfName = NewType("IfName", str)      # имя сетевого интерфейса
Actor = NewType("Actor", str)        # кто действует: telegram:<id>, cli:root, apikey:<id>, system:<модуль>
Fd = NewType("Fd", int)              # открытый файловый дескриптор: только аргументом метода или ответом целиком

_IFNAME = re.compile(r"[A-Za-z0-9_.\-]{1,15}")
_ACTOR = re.compile(r"telegram:[1-9][0-9]{0,18}|cli:root|apikey:[a-z0-9]{1,32}|system:[a-z][a-z0-9_.]{0,63}")


def _moment(v: object) -> bool:
    if not isinstance(v, str) or len(v) > 40:
        return False
    try:
        return datetime.fromisoformat(v).tzinfo is not None
    except ValueError:
        return False


def _addr4(v: object) -> bool:
    if not isinstance(v, str):
        return False
    try:
        return str(ipaddress.IPv4Address(v)) == v
    except ValueError:
        return False


def _net4(v: object) -> bool:
    if not isinstance(v, str) or "/" not in v:
        return False
    try:
        return str(ipaddress.IPv4Network(v, strict=True)) == v
    except ValueError:
        return False


def _wgkey(v: object) -> bool:
    if not isinstance(v, str) or len(v) != 44:
        return False
    try:
        return len(base64.b64decode(v, validate=True)) == 32
    except (binascii.Error, ValueError):
        return False


def _int(v: object) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


# форма псевдонима: что обязано выполняться и на входе, и на выходе
SHAPES: Final[dict[object, Callable[[object], bool]]] = {
    Moment: _moment,
    Bytes: lambda v: _int(v) and v >= 0,                                  # type: ignore[operator]
    Addr4: _addr4,
    Net4: _net4,
    Port: lambda v: _int(v) and 1 <= v <= 65535,                          # type: ignore[operator]
    WgKey: _wgkey,
    IfName: lambda v: isinstance(v, str) and _IFNAME.fullmatch(v) is not None,
    Actor: lambda v: isinstance(v, str) and _ACTOR.fullmatch(v) is not None,
}


@dataclass(frozen=True)
class Max:
    """Предел сверху: длина строки и набора, значение числа."""
    n: int


@dataclass(frozen=True)
class Min:
    """Предел снизу: длина строки и набора, значение числа."""
    n: int


T = TypeVar("T")


@dataclass(frozen=True)
class Page(Generic[T]):
    """Страница списка: элементы и курсор следующей (нет — список кончился)."""
    items: tuple[T, ...]
    next: int | None = None
