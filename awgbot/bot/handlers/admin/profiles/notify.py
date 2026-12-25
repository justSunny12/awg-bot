"""notify.py — тумблер «уведомить пользователя» в слоях правки условий профиля администратором.

Один тумблер на все правки условий (лимит устройств, лимит трафика, период, продление, снятие паузы), по умолчанию
включён. Состояние живёт в данных диалога: колбэки пресетов и приглашения к вводу своего места под него не имеют;
нажатие тумблера перерисовывает тот же слой. Значение уходит аргументом `notify` операции — кому и что сказать,
решает агент.
"""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Final

from aiogram.fsm.context import FSMContext

from awgbot.bot import dialog

KEY: Final = "notify"


def of(memo: Mapping[str, Any]) -> bool:
    """Состояние тумблера в данных диалога; по умолчанию уведомляем."""
    return bool(memo.get(KEY, True))


async def reset_notify(state: FSMContext) -> None:
    """Новый слой правки — тумблер в умолчание."""
    await state.update_data({KEY: True})


async def flipped(state: FSMContext, kind: str, ref: int) -> bool:
    """Перевернуть тумблер живого диалога `kind`/`ref`; закрыт или чужой — нажатие уходит устаревшей кнопке."""
    on = not of(await dialog.alive(state, kind, ref))
    await state.update_data({KEY: on})
    return on


__all__ = ["KEY", "flipped", "of", "reset_notify"]
