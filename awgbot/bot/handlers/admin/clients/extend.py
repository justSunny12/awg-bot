"""extend.py — часть пакета clients (см. __init__): прежняя сборка экрана продления — реестру экранов
вне события (клиента агента в данных нет). Экран продления и вопрос о снятии паузы — views.py,
продление и снятие паузы — renew.py, над агентом."""
from __future__ import annotations

from awgbot.bot import keyboards as kb
from awgbot.bot import texts
from awgbot.bot.handlers.common import call
from awgbot.bot.handlers.admin.panel import _bot


async def extend_screen(services, client_id: int, *, keep: bool = True, notify: bool = True, cancel_to=None):
    """Экран продления или None — профиля нет. Бессрочную не продлевают:
    кнопок срока нет, срок задаётся в «✏️ Изменить»."""
    client = await call(services.db.get_client, client_id)
    if client is None:
        return None
    text = texts.extend_text(client, 0, _bot(services), keep=keep)
    if not client.period_end:
        return text, kb.extend_forever_kb(client_id)
    from awgbot.domain.services import SECONDS_PER_DAY
    cut_days = int(client.grace_pending_cut) // SECONDS_PER_DAY
    remainder = await call(services.remaining_for, client_id)
    # какие сроки продление даст — решает модуль подписок агента (он же откажет в остальных)
    kinds = await call(services.agent.subscription.extend_kinds, client_id)
    return (texts.extend_text(client, cut_days, _bot(services), keep=keep),
            kb.period_kb("extend", client_id, kinds=kinds, keep=keep,
                         has_remainder=remainder > 0, cancel_cb=cancel_to, notify=notify))
