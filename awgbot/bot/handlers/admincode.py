"""admincode.py — код администратора сообщением: аккаунт, приславший код, выпущенный
на сервере (`awg-bot admin code`), становится администратором, добавляется к нему или
остаётся его единственным аккаунтом.

Код принимается от любого аккаунта — незнакомого тоже (иначе первому администратору
не с чего начать) — и только вне ввода (FSM): текст, который ждёт другой экран, сюда не
попадает. Сообщение с кодом удаляется до ответа. Неверные коды от одного аккаунта
считает агент: за пределом он отказывает, не сверяя код, — на такой отказ бот молчит.
"""
from __future__ import annotations

from aiogram import F, Router
from aiogram.filters import StateFilter
from aiogram.types import Message

from awgbot.agent.identity.model import TOO_MANY
from awgbot.bot.handlers.common import call, forget_secret
from awgbot.bot.middleware import forget
from awgbot.bot.notifier import send_notifications
from awgbot.proto.errors import ApiError

router = Router(name="admincode")


async def is_admin_code(message: Message, services=None, **_) -> bool:
    """Фильтр: текст сообщения — по форме кода администратора."""
    shaped = getattr(services, "admin_code_shaped", None)
    return bool(shaped is not None and shaped(message.text or ""))


@router.message(StateFilter(None), F.text, is_admin_code)
async def admin_code(message: Message, services, agent, role: str = "", **_):
    await claim(message, services, agent, (message.text or "").strip(), stranger=role == "activation")


async def claim(message: Message, services, agent, code: str, *, stranger: bool = False) -> None:
    """Предъявить код администратора от имени приславшего — действием агента `identity.claim` под
    ключом события. `stranger` — аккаунт боту незнаком: на код, которого нет, ему не отвечаем — слово
    из двенадцати букв совпадает с формой кода, а незнакомцу бот не отвечает ничем.

    Слова ответа и уведомления остальным аккаунтам администратора (и письмо) — у прежнего слоя:
    кому говорить, он узнаёт по аккаунтам до и после кода, а уведомления людям переходят на события
    отдельным этапом."""
    uid = message.from_user.id
    await forget_secret(message)
    user = message.from_user
    before = set(await call(services.admin_accounts))
    try:
        got = await agent.identity.claim(code)
    except ApiError as e:
        if e.name == "denied" and e.data.get("why") == TOO_MANY:
            return                                        # неверных кодов от аккаунта слишком много — молчим
        if e.name != "failed":
            raise
        res = await call(services.admin_code_refused, uid, e)
    else:
        forget(uid)                                       # роль сменилась — охрана входа спросит агента заново
        res = await call(services.admin_code_accepted, uid, before, got,
                         name=(user.full_name or "").strip()[:128], handle=(user.username or "").strip()[:64])
    # остальным аккаунтам — раньше ответа: смена уже записана, и её тревога не должна зависеть от того,
    # дошёл ли ответ приславшему
    if res["notes"]:
        await send_notifications(message.bot, res["notes"])
    if stranger and res.get("why") == "code_unknown":
        return
    try:
        await message.answer(res["text"])
    except Exception:                                     # noqa: BLE001 — ответ не дошёл: смена и уведомления состоялись
        pass
