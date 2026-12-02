"""notify.py — тумблер «уведомить пользователя» на экранах правки условий профиля администратором.

Один тумблер на все правки условий (лимит устройств, лимит трафика, период, продление, снятие паузы), по умолчанию
включён. Состояние живёт в данных диалога: колбэки пресетов и приглашения к вводу своего места под него не имеют;
нажатие тумблера перерисовывает тот же экран. Значение уходит аргументом `notify` операции — кому и что сказать,
решает агент.
"""
from __future__ import annotations

from typing import Final

from aiogram.fsm.context import FSMContext

KEY: Final = "notify"


async def notify_on(state: FSMContext) -> bool:
    """Состояние тумблера; по умолчанию уведомляем."""
    return bool((await state.get_data()).get(KEY, True))


async def reset_notify(state: FSMContext) -> None:
    """Новый экран правки — тумблер в умолчание."""
    await state.update_data({KEY: True})


__all__ = ["KEY", "notify_on", "reset_notify"]
