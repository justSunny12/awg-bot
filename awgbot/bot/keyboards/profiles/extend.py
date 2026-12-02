"""Клавиатуры периода и продления: под приглашением даты периода — тумблер «уведомить», «➡️ Не менять» (у
окончания ещё «∞ Бессрочно») вместо прежних «-» и «0», «✖️ Отмена»; сроки по два в ряд — у продления под
тумблерами остатка и «уведомить» (сроки срабатывают сразу, тумблеры стоят выше них), у нового профиля — с «∞»;
бессрочной — только путь в «✏️ Изменить».

Какие сроки показать, решает агент (`subscription.extend_kinds` у продления, `subscription.kinds` у создания):
клавиатура лишь раскладывает переданное в порядке установки."""
from __future__ import annotations

from typing import Sequence

from aiogram.types import InlineKeyboardMarkup

from awgbot.bot import ui
from awgbot.bot.callbacks import CancelCB, ClientCB, PeriodCB
from awgbot.bot.keyboards.common import notify_toggle
from awgbot.render import chat
from awgbot.render.profiles import card as card_words
from awgbot.render.profiles import extend as words
from awgbot.render.profiles import period as period_words

EXTEND = "extend"
NEVER = "never"


def period_input_kb(profile: int, *, end: bool, notify: bool = True) -> InlineKeyboardMarkup:
    return ui.rows(
        notify_toggle(notify, ClientCB(action="ntf_period", client_id=profile)),
        [(period_words.KEEP, ClientCB(action="period_keep", client_id=profile)),
         (period_words.FOREVER, ClientCB(action="period_never", client_id=profile)) if end else None],
        (chat.CANCEL, CancelCB(kind="edit", ref=profile)))


def _exit(cancel: ui.Cb) -> tuple[str, str]:
    """«✖️ Отмена» под приглашением (`CancelCB` реестра экранов), иначе «⬅️ Отмена»."""
    packed = cancel if isinstance(cancel, str) else cancel.pack()
    return (chat.CANCEL if packed.startswith(CancelCB.__prefix__ + ":") else chat.CONFIRM_CANCEL), packed


def period_kb(ctx: str, ref: int, kinds: Sequence[tuple[str, str]], *, keep: bool = True,
              has_remainder: bool = False, cancel_cb: ui.Cb | None = None,
              notify: bool | None = None) -> InlineKeyboardMarkup:
    """Сроки `kinds` — пары (вид, подпись установки) в порядке установки. У продления «∞» нет (бессрочной
    продление не делают), тумблер остатка — только при остатке; у нового профиля «∞» — если «бессрочно» среди
    `kinds`. `notify` — тумблер у продления, `None` — без него."""
    extend = ctx == EXTEND
    cancel = cancel_cb or (ClientCB(action="open", client_id=ref) if extend else CancelCB(kind="main"))
    terms = [(words.kind_label(k, label), PeriodCB(kind=k, ctx=ctx, ref=ref, keep=int(keep)))
             for k, label in kinds if k != NEVER]
    never = not extend and any(k == NEVER for k, _ in kinds)
    return ui.rows(
        ((words.KEEP_ON if keep else words.KEEP_OFF), PeriodCB(kind="keep_tgl", ctx=ctx, ref=ref, keep=int(not keep)))
        if extend and has_remainder else None,
        notify_toggle(bool(notify), ClientCB(action="ntf_extend", client_id=ref)) if extend and notify is not None
        else None,
        *ui.grid(terms, 2),
        (words.NEVER, PeriodCB(kind=NEVER, ctx=ctx, ref=ref, keep=0)) if never else None,
        _exit(cancel))


def extend_forever_kb(profile: int) -> InlineKeyboardMarkup:
    """Продление бессрочной: срок задаётся в «✏️ Изменить» — туда и назад."""
    return ui.rows([(card_words.EDIT, ClientCB(action="edit", client_id=profile)),
                    ui.back(ClientCB(action="open", client_id=profile))])


__all__ = ["extend_forever_kb", "period_input_kb", "period_kb"]
