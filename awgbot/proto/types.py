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

Moment = NewType("Moment", str)      # ISO 8601 до секунд со смещением, одна форма: «2026-11-05T14:05:00+03:00»
Bytes = NewType("Bytes", int)        # число байт, ≥ 0
Addr4 = NewType("Addr4", str)        # IPv4-адрес
Net4 = NewType("Net4", str)          # IPv4-сеть в записи CIDR, без битов хоста
IfAddr4 = NewType("IfAddr4", str)    # IPv4-адрес интерфейса с длиной префикса: «169.254.88.1/26» (биты хоста — можно)
Port = NewType("Port", int)          # 1…65535
WgKey = NewType("WgKey", str)        # ключ WireGuard: base64 от 32 байт
IfName = NewType("IfName", str)      # имя сетевого интерфейса
Actor = NewType("Actor", str)        # кто действует: telegram:<id>, cli:root, apikey:<id>, guest:<сторона>, system:<модуль>
Fd = NewType("Fd", int)              # открытый файловый дескриптор: только аргументом метода или ответом целиком

_IFNAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.\-]{0,14}")       # с буквы или цифры: имя уходит аргументом команды
_ACTOR = re.compile(r"telegram:[1-9][0-9]{0,18}|cli:root|apikey:[a-z0-9]{1,32}|guest:[a-z0-9][a-z0-9_-]{0,31}"
                    r"|system:[a-z][a-z0-9_.]{0,63}")


def _moment(v: object) -> bool:
    if not isinstance(v, str) or len(v) > 40:
        return False
    try:
        moment = datetime.fromisoformat(v)
    except ValueError:
        return False
    # одна форма на момент: до секунд, со смещением «+ЧЧ:ММ» — моменты можно сравнивать и строкой у одного смещения
    return moment.tzinfo is not None and moment.isoformat(timespec="seconds") == v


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


def _ifaddr4(v: object) -> bool:
    if not isinstance(v, str) or "/" not in v:
        return False
    try:
        return str(ipaddress.IPv4Interface(v)) == v
    except ValueError:
        return False


def _wgkey(v: object) -> bool:
    if not isinstance(v, str) or len(v) != 44:
        return False
    try:
        return len(base64.b64decode(v, validate=True)) == 32
    except (binascii.Error, ValueError):
        return False


INT_MIN: Final = -(2 ** 63)             # целое провода — в пределах 64 бит: дальше оно ляжет в SQLite
INT_MAX: Final = 2 ** 63 - 1
STR_MAX: Final = 1 << 16                # байт UTF-8 в строке без своего предела: что больше — дескриптором
                                        # или с пределом, названным в договоре (`Annotated[str, Max(n)]`)


def _actor(v: str) -> bool:
    if _ACTOR.fullmatch(v) is None:
        return False
    return not v.startswith("telegram:") or int(v[9:]) <= INT_MAX


def _int(v: object) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


# форма псевдонима: что обязано выполняться и на входе, и на выходе
SHAPES: Final[dict[object, Callable[[object], bool]]] = {
    Moment: _moment,
    Bytes: lambda v: _int(v) and v >= 0,                                  # type: ignore[operator]
    Addr4: _addr4,
    Net4: _net4,
    IfAddr4: _ifaddr4,
    Port: lambda v: _int(v) and 1 <= v <= 65535,                          # type: ignore[operator]
    WgKey: _wgkey,
    IfName: lambda v: isinstance(v, str) and _IFNAME.fullmatch(v) is not None,
    Actor: lambda v: isinstance(v, str) and _actor(v),
}


@dataclass(frozen=True)
class Max:
    """Предел сверху: длина строки и набора, значение числа."""
    n: int


@dataclass(frozen=True)
class Min:
    """Предел снизу: длина строки и набора, значение числа."""
    n: int


@dataclass(frozen=True)
class Applied:
    """Ответ команды, несущей полный образ ресурса: изменился ли хост и какое
    поколение образа теперь принято."""
    changed: bool
    gen: int


T = TypeVar("T")


@dataclass(frozen=True)
class Page(Generic[T]):
    """Страница списка: элементы и курсор следующей (нет — список кончился)."""
    items: tuple[T, ...]
    next: int | None = None
