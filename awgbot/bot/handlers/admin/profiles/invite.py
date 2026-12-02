"""invite.py — приглашение профиля у администратора: экран со ссылкой `t.me/<бот>?start=<код>` новым сообщением и
«🔁 Новое приглашение» из карточки ждущего профиля.

Код выпускает только `users.invite` — и для только что заведённого профиля, и для перевыпуска (прежний гаснет).
Код второй раз не показать: повтор доставки нажатия получает «код уже выдан» — слова входа, карточка остаётся;
сам бот не перевыпускает (прежний код, скорее всего, уже в чате). Всё, что нужно экрану, берётся до выпуска —
предел трафика, конец подписки и имя бота (нет его у порта — у самого бота, ответ `getMe` aiogram держит у себя):
отказ после выпуска потерял бы показанный один раз код, а ссылка без имени бота его бы не донесла. Ждёт ли
профиль приглашения — решает агент (`failed{active}`), бот лишь переводит отказ в слова.
"""
from __future__ import annotations

from typing import Any, Final

from aiogram import Bot, F, Router
from aiogram.types import CallbackQuery, InlineKeyboardMarkup

from awgbot.agent.identity.model import Issued
from awgbot.agent.subscription import api as subscription_api
from awgbot.agent.subscription.model import Sub
from awgbot.agent.traffic import api as traffic_api
from awgbot.agent.traffic.model import Usage
from awgbot.agent.users import api as users_api
from awgbot.agent.users.model import ACTIVE, NO_PROFILE, Profile
from awgbot.bot import show
from awgbot.bot.agent import Link
from awgbot.bot.callbacks import ClientCB
from awgbot.bot.handlers.admin.profiles import common
from awgbot.bot.keyboards.profiles.invite import invite_menu
from awgbot.bot.store import Db
from awgbot.proto.errors import RemoteError
from awgbot.render.clock import Clock
from awgbot.render.profiles import invite as words
from awgbot.render.textfmt.atoms import Toast

WORDS: Final = {NO_PROFILE: Toast.no_profile, ACTIVE: words.ACTIVE}


async def _name(port: Any, bot: Bot) -> str:
    """Имя своего бота для ссылки с кодом: у порта, пусто — у самого бота; не узнать — отказ до выпуска."""
    name = common.bot_name(port) or str((await bot.me()).username or "")
    if not name:
        raise RuntimeError("bot without a username: the invite link cannot be built")
    return name


async def issue(link: Link, clock: Clock, port: Any, bot: Bot, p: Profile, *,
                new: bool) -> tuple[str, InlineKeyboardMarkup]:
    """Сводка профиля `p` и имя бота, затем выпуск кода — (текст, клавиатура) экрана приглашения. Отказы — наружу."""
    n = int(p.id)
    got = common.batch_ok(await link.batch(link.of(subscription_api.Api, "subscription").get.call(n),
                                           link.of(traffic_api.Api, "traffic").month.call(n)))
    sub: Sub = got[0]
    usage: Usage = got[1]
    name = await _name(port, bot)
    issued: Issued = await link.of(users_api.Api, "users").invite(n)
    url = f"https://t.me/{name}?start={issued.code}"
    text = words.invite_screen(clock, url, p.name, device_limit=int(p.device_limit), traffic_limit=int(usage.limit),
                               end=sub.end_shown, new=new)
    return text, invite_menu(words.invite_plain(url), url, n)


async def on_regen(cb: CallbackQuery, callback_data: ClientCB, db: Db, link: Link, clock: Clock, port: Any,
                   **_: Any) -> None:
    """«🔁 Новое приглашение»: всплывашка, нажатое прочь, приглашение новым сообщением внизу."""
    bot, chat_id, _pressed = show.origin(cb)
    try:
        p: Profile = await link.of(users_api.Api, "users").get(callback_data.client_id)
        shown = await issue(link, clock, port, bot, p, new=False)
    except RemoteError as e:
        await common.refused(cb, e, WORDS)
        return
    await cb.answer(words.REISSUED)
    await show.drop_message(cb, db)
    await show.send_menu_to(bot, db, chat_id, *shown)


def make_router() -> Router:
    router = Router(name="admin.profiles.invite")
    router.callback_query(ClientCB.filter(F.action == "regen_invite"))(on_regen)
    return router


__all__ = ["issue", "make_router"]
