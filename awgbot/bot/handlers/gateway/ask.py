"""ask.py — вопрос с сервера AWG, который открывает событие очереди без нажатия.

Событие «вопрос ждёт ответа» доставляет интерфейс событий процесса (runtime/main/gateway.py) — вне
события чата, без клиента агента в руках: вопрос показывается прежней сборкой над сервисами
процесса. Нажатия на вопрос и «⏳ Ответить (N)» — gwask.py (над клиентом агента).
"""
from __future__ import annotations

from awgbot.bot import keyboards as kb
from awgbot.bot import store
from awgbot.bot import texts
from awgbot.bot.handlers.common import call, send_menu_to


async def show_cfg_question(bot, services, chat_id: int) -> bool:
    """Открыть первый вопрос очереди живым меню (новым сообщением); очередь
    пуста — False. Зовётся по событию вопроса."""
    queue = await call(services.cfg_questions)
    if not queue:
        return False
    q = await call(services.cfg_question, queue[0])
    if q is None:
        return False
    msg_id = await send_menu_to(bot, services, chat_id, texts.cfg_question_text(q), kb.gateway_cfg_question_kb(q["section"]))
    # каким сообщением показан вопрос, помнит хранилище бота: итог и отзыв ключей линка поправят
    # его (по отпечатку приглашения), снятый сервером вопрос о копии настроек свернётся под кат
    st = store.of(services)
    if q["section"] == "link" and msg_id:
        await call(st.question_msg_put, "link", chat_id, msg_id, texts.cfg_question_text(q), str(q.get("fp") or ""))
    if q["section"] in ("keep", "keep_dev", "keep_same") and msg_id:
        await call(st.question_msg_put, "keep", chat_id, msg_id, texts.cfg_question_text(q))
    return True


async def show_question_event(bot, services, chat_id: int, section: str) -> bool:
    """Событие «вопрос ждёт ответа»: вопрос раздела ещё висит — первый вопрос очереди живым меню
    (одно живое меню — один вопрос: событие второго раздела снова открывает первый в очереди, как
    прежде второй вызов крючка канала); раздел уже решён — False, показывать нечего."""
    if section not in await call(services.cfg_questions):
        return False
    return await show_cfg_question(bot, services, chat_id)
