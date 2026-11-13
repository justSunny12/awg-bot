"""notify.py — часть пакета clients (см. __init__): тумблер «уведомить пользователя»
на экранах правки условий профиля администратором.

Один тумблер на все правки условий (лимит устройств, лимит трафика, период,
продление, снятие паузы): «✅ Уведомить» / «☑️ Не уведомлять», по умолчанию
включён. Состояние живёт в FSM-данных (notify) — колбэки пресетов и
приглашения к вводу своего места под него не имеют; нажатие тумблера
перерисовывает тот же экран (обработчик — views.py, экраны — над агентом).
Блокировка держит тумблер в колбэке — у неё экран без FSM
(handlers/admin/blocks.py). Здесь — состояние тумблера и событие правки
условий пользователю, которое шлют обработчики записи (edit, extend)."""
from __future__ import annotations

import asyncio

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


def profile_ref(client) -> dict:
    """Поле-ссылка события на профиль: номер и имя на момент правки."""
    return {"id": int(client.id), "name": str(client.name or "")}


def _owner_to(services, client):
    """Участник профиля — адресат события «пользователю» (то же правило, что у мест
    выпуска прежнего слоя: профиля нет или он ничей — некому)."""
    from awgbot.agent.access.model import ProfileId
    from awgbot.proto.errors import ApiError
    from awgbot.proto.eventq import To
    try:
        pid = int(services.agent.users.get(ProfileId(int(client.id))).participant or 0)
    except ApiError as e:
        if e.name != "failed":                         # профиля уже нет — да; прочий отказ — наверх
            raise
        return None
    return To("user", pid) if pid > 0 else None


async def tell_owner(services, client, notify: bool, kind: str, variant: str, fields: dict) -> None:
    """Событие правки условий пользователю — по тумблеру (`tells_owner`); кнопка
    «💳 Подписка» — из каталога события."""
    if not tells_owner(client, notify):
        return

    def say() -> None:
        to = _owner_to(services, client)
        if to is not None:
            services.agent.events.emit(kind, variant, fields, to=[to])
    await asyncio.to_thread(say)
