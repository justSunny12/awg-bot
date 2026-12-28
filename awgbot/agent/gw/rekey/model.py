"""model.py — типы договора gw.rekey: переход линка на новые ключи по приглашению сервера.

Состояние `switched` пишется до применения; решает сервер (его ответ на новых ключах — фиксация), шлюз держит оба
конфига до решения. Человека шлюз не спрашивает; `auto` — довоз I1 (`i1`) и ключи после кода сопряжения (`join`):
у них нет итоговых событий человеку.

Фазы: `ready` — новые ключи приняты, ждём `link_go`; `switched` — конфиг перехода поставлен (пишется до постановки),
ждём ответа сервера `SWITCH_S`; `back` — вернулись на прежние и ищем рабочий конфиг; `declined` — метка отказа
(повтор того же номера — отказ без работы). Переход после фиксации
не оставляет ничего (`state()` — `None`); переход после кода сопряжения (`auto = join`), закреплённый на новых
ключах, сообщается порту `JoinSide.fixed()` в той же транзакции, что его снятие.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Final, Literal

from awgbot.proto.types import Max
from awgbot.proto.types import KeyPrint

Phase = Literal["ready", "switched", "back", "declined"]
Auto = Literal["", "i1", "join"]
Box = Annotated[str, Max(65_536)]                # ящик `link_next.box` в сессии сопряжения (`wire.sas.seal`, hex)


@dataclass(frozen=True)
class Rekey:
    """Переход ключей: что ждёт, отпечаток новых ключей, вид смены (`auto`)."""
    phase: Phase
    key_print: KeyPrint
    auto: Auto


SWITCH_S: Final = 90                             # ответ сервера на новых ключах — иначе назад на прежние
SEARCH_S: Final = 24 * 3600                      # поиск рабочего конфига после возврата
SEARCH_STEP_S: Final = (180, 1800)               # шаг поиска удваивается от и до
DEAD_STEP_S: Final = 30                          # замер рукопожатия в поиске — не чаще; «мёртв» — два замера подряд
READY_KEEP_S: Final = 24 * 3600                  # принятые ключи без `link_go` снимаются (сервер не повёл)
DECLINED_KEEP_S: Final = 24 * 3600               # метка отказа: повтор того же номера — отказ без работы
TICK_S: Final = 10                               # ход такта — раз в столько, пока запись перехода есть
GUARD_S: Final = 300                             # страховочный ход такта — всегда: цепочку ходов, оборванную чем угодно, продолжит он
SETTINGS: Final = ()                             # порог «линк мёртв» — у `gw.host` (`LinkPeer.alive`)

__all__ = ["Auto", "Box", "DEAD_STEP_S", "DECLINED_KEEP_S", "GUARD_S", "Phase", "READY_KEEP_S",
           "Rekey", "SEARCH_S", "SEARCH_STEP_S", "SETTINGS", "SWITCH_S", "TICK_S"]
