"""notify.py — часть пакета clients (см. __init__): тумблер «уведомить пользователя»
на экранах правки условий профиля администратором.

Один тумблер на все правки условий (лимит устройств, лимит трафика, период,
продление, снятие паузы): «✅ Уведомить» / «☑️ Не уведомлять», по умолчанию
включён. Состояние живёт в FSM-данных (notify) — колбэки пресетов и
приглашения к вводу своего места под него не имеют; нажатие тумблера
перерисовывает тот же экран (обработчик — views.py, экраны — над агентом).
Блокировка держит тумблер в колбэке — у неё экран без FSM
(handlers/admin/blocks.py). Здесь — состояние тумблера и правило «говорить ли
пользователю»; само событие правки условий выпускают модули агента при записи
(обработчики edit и extend передают им тумблер)."""
from __future__ import annotations

from aiogram.fsm.context import FSMContext


async def notify_on(state: FSMContext) -> bool:
    """Состояние тумблера; по умолчанию уведомляем."""
    return bool((await state.get_data()).get("notify", True))


async def reset_notify(state: FSMContext) -> None:
    """Новый экран правки — тумблер в умолчание."""
    await state.update_data(notify=True)


def tells_owner(client, notify: bool) -> bool:
    """Говорить ли пользователю о правке его условий: тумблер включён, у профиля есть
    аккаунт Telegram и это не профиль администратора (правку он видит на экране)."""
    tg = int(getattr(client, "tg_id", 0) or 0)
    from awgbot.common import config
    return bool(notify) and bool(tg) and tg != config.ADMIN_ID
