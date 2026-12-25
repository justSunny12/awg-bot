"""Кнопки мастера нового профиля: откуда начат, «изменить» у ответа, ряды чисел и сроков. «Отмена» любого шага — экран,
откуда начали."""
from __future__ import annotations

from collections.abc import Sequence
from typing import Final

from awgbot.bot import ui
from awgbot.bot.callbacks import CancelCB, Menu, PeriodCB, PresetCB
from awgbot.bot.keyboards.presets import DEVS_PRESETS, TRAFFIC_PRESETS, bare
from awgbot.bot.keyboards.profiles import kinds as kinds_kb
from awgbot.bot.keyboards.profiles import roster
from awgbot.bot.keyboards.profiles.terms import MAIN
from awgbot.render import chat
from awgbot.render.profiles import kinds as kinds_words
from awgbot.render.profiles import terms

CREATE: Final = "create"                # контекст кнопок срока (`PeriodCB.ctx`) и вид диалога
HOSTS: Final = {roster.NEW: MAIN, **{cb: which for which, cb in roster.NEW_FROM.items()}}    # «➕ Профиль» → откуда
# шаги; у чисел — он же вид пресета (`PresetCB.kind`), у ответа — действие «изменить»
NAME: Final = "new_name"
DEVICES: Final = "new_devs"
TRAFFIC: Final = "new_traffic"


def change(step: str) -> str:
    return ui.word(terms.CHANGE, Menu(action=step))


def _cancel(back: str) -> tuple[str, CancelCB]:
    return chat.NO, CancelCB(kind=back)


def numbers(step: str, back: str) -> str:
    return (bare(step, 0, DEVS_PRESETS if step == DEVICES else TRAFFIC_PRESETS)
            + ui.row((chat.PRESET_OTHER, PresetCB(kind=step, val=-1)), _cancel(back)))


def periods(kinds: Sequence[tuple[str, str]], back: str) -> str:
    """Сроки — виды установки `(вид, подпись)` в её порядке; «∞ Бессрочно» — если бессрочная среди них есть."""
    never = PeriodCB(kind=kinds_kb.NEVER, ctx=CREATE, keep=0)
    return (ui.row(*kinds_kb.terms(kinds, CREATE, 0, keep=True))
            + ui.row((kinds_words.FOREVER, never) if any(k == kinds_kb.NEVER for k, _ in kinds) else None, _cancel(back)))


__all__ = ["CREATE", "DEVICES", "HOSTS", "NAME", "TRAFFIC", "change", "numbers", "periods"]
