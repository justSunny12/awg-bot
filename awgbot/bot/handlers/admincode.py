"""admincode.py — код администратора сообщением: аккаунт, приславший код, выпущенный
на сервере (`awg-bot admin code`), становится администратором, добавляется к нему или
остаётся его единственным аккаунтом.

Код принимается от любого аккаунта — незнакомого тоже (иначе первому администратору
не с чего начать) — и только вне ввода (FSM): текст, который ждёт другой экран, сюда не
попадает. Сообщение с кодом удаляется до ответа. Неверные коды от одного аккаунта —
не чаще нескольких в десять минут: дальше молчание.
"""
from __future__ import annotations

import time

from aiogram import F, Router
from aiogram.filters import StateFilter
from aiogram.types import Message

from awgbot.bot.handlers.common import call, forget_secret
from awgbot.bot.middleware import forget
from awgbot.bot.notifier import send_notifications
from awgbot.proto.errors import ApiError

router = Router(name="admincode")

WRONG_MAX = 5                            # неверных кодов от аккаунта за окно — дальше молчим
WRONG_WINDOW_S = 600
_wrong: dict[int, list[float]] = {}


async def is_admin_code(message: Message, services=None, **_) -> bool:
    """Фильтр: текст сообщения — по форме кода администратора."""
    shaped = getattr(services, "admin_code_shaped", None)
    return bool(shaped is not None and shaped(message.text or ""))


def _quiet(uid: int, now: float) -> bool:
    seen = [t for t in _wrong.get(uid, []) if now - t < WRONG_WINDOW_S]
    _wrong[uid] = seen
    return len(seen) >= WRONG_MAX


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
    now = time.monotonic()
    if _quiet(uid, now):
        return
    user = message.from_user
    before = set(await call(services.admin_accounts))
    try:
        got = await agent.identity.claim(code)
    except ApiError as e:
        if e.name != "failed":
            raise
        res = await call(services.admin_code_refused, uid, e)
    else:
        forget(uid)                                       # роль сменилась — охрана входа спросит агента заново
        res = await call(services.admin_code_accepted, uid, before, got,
                         name=(user.full_name or "").strip()[:128], handle=(user.username or "").strip()[:64])
    if res["ok"]:
        _wrong.pop(uid, None)
    elif res.get("why") != "following":                   # решения пишет второй сервер: код жив — не неверный
        _wrong.setdefault(uid, []).append(now)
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
