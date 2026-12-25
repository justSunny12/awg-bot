"""Ряд слоя даты периода: тумблер «уведомить», «➡️ Не менять» и у окончания «∞ Бессрочно» — вместо ввода. Данные «Не
менять» и «Бессрочно» несут шаг: кнопка шага начала, нажатая на шаге окончания (двойной тап), — устаревшая, а не «не
менять» окончания."""
from __future__ import annotations

from typing import Final

from awgbot.bot import ui
from awgbot.bot.callbacks import ClientCB
from awgbot.bot.keyboards.common import notify_toggle
from awgbot.render.profiles import kinds as kinds_words
from awgbot.render.profiles import period as words

START: Final = "start"
END: Final = "end"
KEEP: Final = "period_keep"
NEVER: Final = "period_never"
TOGGLE: Final = "ntf_period"


def action(what: str, step: str) -> str:
    """Действие кнопки «Не менять»/«Бессрочно» (`KEEP`/`NEVER`) на шаге `step`."""
    return f"{what}_{step}"


def row(profile: int, step: str, *, notify: bool) -> str:
    def to(what: str) -> ClientCB:
        return ClientCB(action=action(what, step), client_id=profile)
    return ui.row(notify_toggle(notify, ClientCB(action=TOGGLE, client_id=profile)), (words.KEEP, to(KEEP)),
                  (kinds_words.FOREVER, to(NEVER)) if step == END else None)


__all__ = ["END", "KEEP", "NEVER", "START", "TOGGLE", "action", "row"]
