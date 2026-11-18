"""model.py — типы договора gw.rekey: переход линка на новые ключи по приглашению сервера.

Состояние `switched` пишется до применения; решает сервер (его ответ на новых ключах — фиксация), шлюз держит оба
конфига до решения. Без вопроса человеку идут довоз I1 (`auto = i1`) и ключи после кода сопряжения (`auto = join`).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Final, Literal

from awgbot.proto.types import Max, Moment

Phase = Literal["asked", "ready", "switched", "back", "declined"]
Auto = Literal["", "i1", "join"]
KeyPrint = Annotated[str, Max(16)]               # `wire.gwchan.prints.key_fp`
Box = Annotated[str, Max(65_536)]                # ящик `link_next.box` в сессии сопряжения (`wire.sas.seal`, hex)


@dataclass(frozen=True)
class Rekey:
    """Переход ключей: что ждёт, отпечаток новых ключей, без вопроса ли, с какого момента."""
    phase: Phase
    key_print: KeyPrint
    auto: Auto
    since: Moment


SWITCH_S: Final = 90                             # ответ сервера на новых ключах — иначе назад на прежние
SEARCH_S: Final = 24 * 3600                      # поиск рабочего конфига после возврата
SEARCH_STEP_S: Final = (180, 1800)               # шаг поиска удваивается от и до
TICK_S: Final = 10
SETTINGS: Final = ()                             # порог «линк мёртв» — `gw.host` (`Link.alive`), двумя замерами подряд

__all__ = ["Auto", "Box", "KeyPrint", "Phase", "Rekey", "SEARCH_S", "SEARCH_STEP_S", "SETTINGS", "SWITCH_S", "TICK_S"]
