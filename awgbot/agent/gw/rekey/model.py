"""model.py — типы договора gw.rekey: переход линка на новые ключи по приглашению сервера.

Состояние `switched` пишется до применения; решает сервер (его ответ на новых ключах — фиксация), шлюз держит оба
конфига до решения. Без вопроса человеку идут довоз I1 (`auto = i1`) и ключи после кода сопряжения (`auto = join`).

Фазы: `asked` — новые ключи ждут человека; `ready` — согласие дано (или без вопроса), ждём `link_go`; `switched` —
конфиг перехода поставлен (пишется до постановки), ждём ответа сервера `SWITCH_S`; `back` — вернулись на прежние и
ищем рабочий конфиг; `declined` — метка отказа (повтор того же номера — отказ без вопроса); `fixed` — переход после
кода сопряжения (`auto = join`) закреплён ответом сервера на новых ключах: запись без конфигов, `since` — момент
фиксации. По ней `gw.join` ставит полную обвязку (смену, закреплённую в этом сопряжении, он узнаёт по `since` не
раньше своего подтверждения кода); живёт до следующего перехода или `FIXED_KEEP_S`. Обычный переход после фиксации
не оставляет ничего (`state()` — `None`).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Final, Literal

from awgbot.proto.types import Max, Moment

Phase = Literal["asked", "ready", "switched", "back", "declined", "fixed"]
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
DEAD_STEP_S: Final = 30                          # замер рукопожатия в поиске — не чаще; «мёртв» — два замера подряд
ASKED_KEEP_S: Final = 24 * 3600                  # висящий вопрос и согласие без `link_go` снимаются (сервер не повёл)
DECLINED_KEEP_S: Final = 24 * 3600               # метка отказа: повтор того же номера — отказ без вопроса
FIXED_KEEP_S: Final = 24 * 3600                  # запись закреплённого перехода после кода сопряжения
TICK_S: Final = 10
SETTINGS: Final = ()                             # порог «линк мёртв» — настройка `gw.host` (`HANDSHAKE_MAX_AGE`)

__all__ = ["ASKED_KEEP_S", "Auto", "Box", "DEAD_STEP_S", "DECLINED_KEEP_S", "FIXED_KEEP_S", "KeyPrint", "Phase",
           "Rekey", "SEARCH_S", "SEARCH_STEP_S", "SETTINGS", "SWITCH_S", "TICK_S"]
