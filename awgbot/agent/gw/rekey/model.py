"""model.py — типы договора gw.rekey: переход линка на новые ключи по приглашению сервера.

Состояние `switched` пишется до применения; решает сервер (его ответ на новых ключах — фиксация), шлюз держит оба
конфига до решения. Без вопроса человеку идут довоз I1 (`auto = i1`) и ключи после кода сопряжения (`auto = join`).

Фазы: `asked` — новые ключи ждут человека; `ready` — согласие дано (или без вопроса), ждём `link_go`; `switched` —
конфиг перехода поставлен (пишется до постановки), ждём ответа сервера `SWITCH_S`; `back` — вернулись на прежние и
ищем рабочий конфиг; `declined` — метка отказа (повтор того же номера — отказ без вопроса). Переход после фиксации
не оставляет ничего (`state()` — `None`); переход после кода сопряжения (`auto = join`), закреплённый на новых
ключах, сообщается порту `JoinSide.fixed()` в той же транзакции, что его снятие.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Final, Literal

from awgbot.proto.types import Max

Phase = Literal["asked", "ready", "switched", "back", "declined"]
Auto = Literal["", "i1", "join"]
KeyPrint = Annotated[str, Max(16)]               # `wire.gwchan.prints.key_fp`
Box = Annotated[str, Max(65_536)]                # ящик `link_next.box` в сессии сопряжения (`wire.sas.seal`, hex)


@dataclass(frozen=True)
class Rekey:
    """Переход ключей: что ждёт, отпечаток новых ключей, без вопроса ли."""
    phase: Phase
    key_print: KeyPrint
    auto: Auto


SWITCH_S: Final = 90                             # ответ сервера на новых ключах — иначе назад на прежние
SEARCH_S: Final = 24 * 3600                      # поиск рабочего конфига после возврата
SEARCH_STEP_S: Final = (180, 1800)               # шаг поиска удваивается от и до
DEAD_STEP_S: Final = 30                          # замер рукопожатия в поиске — не чаще; «мёртв» — два замера подряд
ASKED_KEEP_S: Final = 24 * 3600                  # висящий вопрос и согласие без `link_go` снимаются (сервер не повёл)
DECLINED_KEEP_S: Final = 24 * 3600               # метка отказа: повтор того же номера — отказ без вопроса
TICK_S: Final = 10
SETTINGS: Final = ()                             # порог «линк мёртв» — у `gw.host` (`LinkPeer.alive`)

__all__ = ["ASKED_KEEP_S", "Auto", "Box", "DEAD_STEP_S", "DECLINED_KEEP_S", "KeyPrint", "Phase",
           "Rekey", "SEARCH_S", "SEARCH_STEP_S", "SETTINGS", "SWITCH_S", "TICK_S"]
