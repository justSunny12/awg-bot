"""model.py — типы договора модуля resolver.

Свой резолвер пользователей: DNS в выдаваемых конфигах указывает на адрес этого
хоста в подсети пользователей. Режим `private` — оба адреса DNS свои; `public`
— хотя бы один публичный, на свой можно перейти. Адрес резолвера привязан к
подсети, поэтому переход идёт вместе с переездом на новый интерфейс.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Literal

from awgbot.proto.types import Addr4, Max

Mode = Literal["private", "public"]
Decision = Literal["", "pending", "dismissed"]           # решение администратора: нет / перейти / не предлагать
Prefix = Annotated[str, Max(15)]                         # подсеть пользователей префиксом: «10.8.1»
DnsField = Annotated[str, Max(64)]


@dataclass(frozen=True)
class ResolverInfo:
    dns1: DnsField
    dns2: DnsField
    target: Annotated[str, Max(15)]                      # адрес своего резолвера для нынешней подсети
    mode: Mode
    decision: Decision
    installed: bool                                      # резолвер на хосте поставлен


What = Literal["down", "restored"]
Hint = Literal["", "unit_inactive", "no_answer"]         # почему молчит: юнит не активен / жив, но не отвечает


@dataclass(frozen=True)
class ResolverNote:
    """Что сказать администратору по такту: резолвер замолчал или снова отвечает."""
    what: What
    addrs: list[Addr4]
    hint: Hint
