"""reserve.py — слова отказов кнопок хода резерва: переезд, возврат, «вернуть без …», просьба вернуть
пользователей второго сервера, пульт, «не ждать», возврат записи гостю, просьба гостевого экземпляра
о возврате.

Тела резерва отказывают словами (причины в состоянии пары — уже словами: кодами они заговорят у
автоматов резерва), агент отдаёт их как есть в `data.said` — те же, что прежний обработчик показывал
текстом отказа; размеченные тем, кто отказал, — своим кодом (разметку снимает показ). У возврата записи
гостю и просьбы гостя о возврате отказы — кодами, слова — прежние всплывашки обработчиков.
"""
from __future__ import annotations

from typing import Callable, Final, Mapping, Union

from awgbot.agent.reserve.move.model import NO_LINK, REFUSED, REFUSED_MARKED, STALE
from awgbot.bot.texts.reserve.section import REARM_NO_LINK, REARM_STALE

GUEST_NO_LINK: Final = "Нет связи с ботом резерва — попробуй через минуту"

Entry = Union[str, Callable[[Mapping[str, object]], str]]

# действия, чей отказ — слова тела
SAID_OPS: Final = ("reserve.move", "reserve.return_start", "reserve.force", "reserve.evict", "reserve.pult_give",
                   "reserve.c9_drop")


def _said(data: Mapping[str, object]) -> str:
    return str(data.get("said") or "")


WORDS: Final[Mapping[tuple[str, str], Entry]] = {
    **{(op, REFUSED): _said for op in SAID_OPS},
    **{(op, REFUSED_MARKED): _said for op in SAID_OPS},
    ("reserve.rearm", STALE): REARM_STALE,
    ("reserve.rearm", NO_LINK): REARM_NO_LINK,
    ("reserve.guest_back", NO_LINK): GUEST_NO_LINK,
}
MARKUP: Final = frozenset((op, REFUSED_MARKED) for op in SAID_OPS)

__all__ = ["GUEST_NO_LINK", "MARKUP", "SAID_OPS", "WORDS"]
