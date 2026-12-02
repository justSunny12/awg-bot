"""Клавиатуры нового профиля и удаления: пресеты устройств и трафика мастера с «✖️ Отмена» на главную, сроки по два в
ряд и «∞» (если бессрочная есть среди видов установки), «👤 В карточку» под приглашением, подтверждение удаления и
«🔁 Повторить» после частичного."""
from __future__ import annotations

from typing import Final, Sequence

from aiogram.types import InlineKeyboardMarkup

from awgbot.bot import ui
from awgbot.bot.callbacks import CancelCB, ClientCB, Menu, PeriodCB
from awgbot.bot.keyboards.common import confirm
from awgbot.bot.keyboards.presets import DEVS_PRESETS, TRAFFIC_PRESETS, presets_kb
from awgbot.render import chat
from awgbot.render.profiles import create as words

CREATE: Final = "create"              # контекст кнопок срока мастера (`PeriodCB.ctx`)
NEVER: Final = "never"


def new_profile_devs_kb() -> InlineKeyboardMarkup:
    return presets_kb("new_devs", 0, DEVS_PRESETS, CancelCB(kind="main"))


def new_profile_traffic_kb() -> InlineKeyboardMarkup:
    return presets_kb("new_traffic", 0, TRAFFIC_PRESETS, CancelCB(kind="main"))


def period_kb(kinds: Sequence[tuple[str, str]]) -> InlineKeyboardMarkup:
    """Сроки мастера — виды установки `(вид, подпись)` в её порядке; бессрочная — отдельным рядом «∞»."""
    timed = [(words.period_label(k, label), PeriodCB(kind=k, ctx=CREATE, ref=0, keep=1))
             for k, label in kinds if k != NEVER]
    forever = any(k == NEVER for k, _ in kinds)
    return ui.rows(*ui.grid(timed, 2),
                   (words.FOREVER, PeriodCB(kind=NEVER, ctx=CREATE, ref=0, keep=0)) if forever else None,
                   (chat.CANCEL, CancelCB(kind="main")))


def to_client_card(profile: int) -> InlineKeyboardMarkup:
    return ui.rows([(words.TO_CARD, ClientCB(action="open", client_id=profile)), ui.to_menu(Menu(action="main"))])


def client_delete_confirm(profile: int) -> InlineKeyboardMarkup:
    return confirm(ClientCB(action="edit", client_id=profile), words.DELETE_DO,
                   ClientCB(action="delete_yes", client_id=profile))


def client_delete_retry(profile: int) -> InlineKeyboardMarkup:
    """Профиль не удалён (AWG не снял устройства): повторить или назад в карточку."""
    return ui.rows([(words.RETRY, ClientCB(action="delete_yes", client_id=profile)),
                    ui.back(ClientCB(action="open", client_id=profile))])


__all__ = ["client_delete_confirm", "client_delete_retry", "new_profile_devs_kb", "new_profile_traffic_kb",
           "period_kb", "to_client_card"]
