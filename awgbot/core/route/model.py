"""model.py — типы договора модуля route: маркировка VPN-транзита."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated

from awgbot.proto.types import Addr4, IfName, Max, Min, Net4

SETS = 4096                              # наборов в таблице транзита
MEMBERS = 1024                           # адресов в наборе устройств
RULES = 2048                             # правил маркировки
SUBNETS = 8                              # подсетей пользователей (в переезд их две)
SetName = Annotated[str, Max(31)]        # имя набора; форму проверяет core
Mark = Annotated[int, Min(1), Max(0x7FFFFFFF)]


@dataclass(frozen=True)
class Rule:
    """Правило маркировки: трафик с адреса из набора устройств на адрес из
    набора назначений получает метку транзита."""
    src: SetName
    dst: SetName


@dataclass(frozen=True)
class SetState:
    """Набор таблицы транзита в ядре."""
    name: SetName
    count: int                                     # сколько в нём адресов
    learned: bool                                  # набор назначений: наполняет резолвер; иначе — набор устройств


@dataclass(frozen=True)
class Members:
    """Состав набора в ядре."""
    name: SetName
    addrs: tuple[Addr4, ...]


@dataclass(frozen=True)
class State:
    """Транзит со слов ядра."""
    table: bool                                    # таблица стоит
    sets: tuple[SetState, ...]
    rules: int                                     # правил маркировки в ядре
    hooks: tuple[Net4, ...]                        # подсети, чей трафик заходит в маркировку: пусто — выключена
    clamps: tuple[IfName, ...]                     # линки, на которых подрезается MSS
