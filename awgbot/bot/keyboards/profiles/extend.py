"""Ряды слоя продления: сроки, под ними тумблеры остатка (только при остатке) и «уведомить», «Отмена» — экран, где
нажали; бессрочной — только путь к её периоду. «∞» у продления нет: бессрочной продление не делают."""
from __future__ import annotations

from collections.abc import Sequence
from typing import Final

from awgbot.bot import ui
from awgbot.bot.callbacks import CancelCB, ClientCB, PeriodCB
from awgbot.bot.keyboards.common import notify_toggle
from awgbot.bot.keyboards.profiles.kinds import NEVER
from awgbot.bot.keyboards.profiles.roster import EXPIRING
from awgbot.bot.keyboards.profiles.terms import CARD
from awgbot.render import chat
from awgbot.render.profiles import extend as words
from awgbot.render.profiles import kinds as kind_words

EXTEND: Final = "extend"                # контекст кнопок срока (`PeriodCB.ctx`) и вид диалога
MAIN: Final = "main"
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
    def to(kind: str, left: bool) -> PeriodCB:
        return PeriodCB(kind=kind, ctx=EXTEND, ref=profile, keep=int(left))
    return (ui.row(*((kind_words.label(k, label), to(k, keep)) for k, label in kinds if k != NEVER))
            + ui.row((words.KEEP_ON if keep else words.KEEP_OFF, to(KEEP_TOGGLE, not keep)) if has_remainder else None,
                     notify_toggle(notify, ClientCB(action=TOGGLE, client_id=profile)), _cancel(host, profile)))


def forever(profile: int, host: str) -> str:
    return ui.row((words.TO_PERIOD, ClientCB(action="edit_period", client_id=profile)), _cancel(host, profile))


__all__ = ["EXTEND", "FROM_LIST", "FROM_MAIN", "HOSTS", "KEEP", "KEEP_TOGGLE", "TOGGLE", "forever", "host_ref", "rows"]
