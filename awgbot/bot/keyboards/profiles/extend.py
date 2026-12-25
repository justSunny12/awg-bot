"""Ряды слоя продления: сроки, под ними тумблеры остатка (только при остатке) и «уведомить», «Отмена» — экран, где
нажали; бессрочной — только путь к её периоду. «∞» у продления нет: бессрочной продление не делают."""
from __future__ import annotations

from collections.abc import Sequence
from typing import Final

from awgbot.bot import ui
from awgbot.bot.callbacks import CancelCB, ClientCB, PeriodCB
from awgbot.bot.keyboards.common import notify_toggle
from awgbot.bot.keyboards.profiles import kinds as kinds_kb
from awgbot.bot.keyboards.profiles.roster import EXPIRING
from awgbot.bot.keyboards.profiles.terms import CARD, MAIN
from awgbot.render import chat
from awgbot.render.profiles import extend as words

EXTEND: Final = "extend"                # контекст кнопок срока (`PeriodCB.ctx`) и вид диалога
FROM_MAIN: Final = "extend_main"
FROM_LIST: Final = "extend_exp"
HOSTS: Final = {EXTEND: CARD, FROM_LIST: EXPIRING, FROM_MAIN: MAIN}      # действие «продлить» → экран под слоем
KEEP: Final = "keep"                    # остаток в данных диалога
KEEP_TOGGLE: Final = "keep_tgl"
TOGGLE: Final = "ntf_extend"


def host_ref(host: str, profile: int) -> int:
    """Параметр экрана под слоем: номер — только у карточки."""
    return profile if host == CARD else 0


def _cancel(host: str, profile: int) -> tuple[str, CancelCB]:
    return chat.NO, CancelCB(kind=host, ref=host_ref(host, profile))


def rows(profile: int, host: str, kinds: Sequence[tuple[str, str]], *, keep: bool, has_remainder: bool, notify: bool) -> str:
    """`kinds` — пары (вид, подпись установки) в порядке установки."""
    remainder = PeriodCB(kind=KEEP_TOGGLE, ctx=EXTEND, ref=profile, keep=int(not keep))
    return (ui.row(*kinds_kb.terms(kinds, EXTEND, profile, keep=keep))
            + ui.row((words.KEEP_ON if keep else words.KEEP_OFF, remainder) if has_remainder else None,
                     notify_toggle(notify, ClientCB(action=TOGGLE, client_id=profile)), _cancel(host, profile)))


def forever(profile: int, host: str) -> str:
    return ui.row((words.TO_PERIOD, ClientCB(action="edit_period", client_id=profile)), _cancel(host, profile))


__all__ = ["EXTEND", "FROM_LIST", "FROM_MAIN", "HOSTS", "KEEP", "KEEP_TOGGLE", "TOGGLE", "forever", "host_ref", "rows"]
