"""invite.py — приглашение профиля у администратора: выпуск кода со ссылкой `t.me/<бот>?start=<код>` и «🔁 Новое
приглашение» карточки ждущего профиля.

Код выпускает только `users.invite` — и для только что заведённого профиля, и для перевыпуска (прежний гаснет).
Код второй раз не показать: повтор доставки нажатия получает «код уже выдан» — слова входа, карточка остаётся;
сам бот не перевыпускает (прежний код, скорее всего, уже в чате). Всё, что нужно экрану, берётся до выпуска —
предел трафика, конец подписки и имя бота (нет его у порта — у самого бота, ответ `getMe` aiogram держит у себя):
отказ после выпуска потерял бы показанный один раз код, а ссылка без имени бота его бы не донесла. Ждёт ли
профиль приглашения — решает агент (`failed{active}`): карточка, с которой нажали, устарела — свежая и почему.

Перевыпуск: карточка остаётся живым меню, приглашение — под ней, прежнее приглашение чата уходит: его код погашен. Два
нажатия выпустили бы два кода, и показанный первым был бы мёртв, поэтому нажатое сообщение берётся до чтений
(`dialog.pressing`). Ответа на выпуск нет — вышел ли код, неизвестно: карточка, прочитанная заново, с отказом; её «🔁»
выпустит новый.
"""
from __future__ import annotations

from typing import Any

from aiogram import Bot, F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardMarkup

from awgbot.agent.identity.model import Issued
from awgbot.agent.subscription import api as subscription_api
from awgbot.agent.subscription.model import Sub
from awgbot.agent.traffic import api as traffic_api
from awgbot.agent.traffic.model import Usage
from awgbot.agent.users import api as users_api
from awgbot.agent.users.model import ACTIVE, NO_PROFILE, Profile
from awgbot.bot import dialog, errors, links, outcome, reads, show
from awgbot.bot.agent import Link
from awgbot.bot.callbacks import ClientCB
from awgbot.bot.handlers.admin.profiles import common
from awgbot.bot.keyboards.profiles.invite import invite_menu
from awgbot.bot.keyboards.profiles.terms import CARD
from awgbot.bot.store import Db
from awgbot.proto.errors import RemoteError
from awgbot.render.clock import Clock
from awgbot.render.profiles import invite as words


async def _name(port: Any, bot: Bot) -> str:
    """Имя своего бота для ссылки с кодом: у порта, пусто — у самого бота; не узнать — отказ до выпуска."""
    name = links.bot_name(port) or str((await bot.me()).username or "")
    if not name:
        raise RuntimeError("bot without a username: the invite link cannot be built")
    return name


async def issue(link: Link, clock: Clock, port: Any, bot: Bot, p: Profile, *,
                new: bool) -> tuple[str, InlineKeyboardMarkup]:
    """Сводка профиля `p` и имя бота, затем выпуск кода — (текст, клавиатура) экрана приглашения. Отказы — наружу."""
    n = int(p.id)
    got = reads.batch_ok(await link.batch(link.of(subscription_api.Api, "subscription").get.call(n),
                                          link.of(traffic_api.Api, "traffic").month.call(n)), NO_PROFILE)
    sub: Sub = got[0]
    usage: Usage = got[1]
    name = await _name(port, bot)
    issued: Issued = await link.of(users_api.Api, "users").invite(n)
    url = f"https://t.me/{name}?start={issued.code}"
    text = words.invite_screen(clock, url, p.name, device_limit=int(p.device_limit), traffic_limit=int(usage.limit),
                               end=sub.end_shown, new=new)
    return text, invite_menu(words.invite_plain(url), url, n)


async def on_regen(cb: CallbackQuery, callback_data: ClientCB, state: FSMContext, db: Db, link: Link, clock: Clock,
                   port: Any, **data: Any) -> None:
    """«🔁 Новое приглашение»: приглашение под карточкой и всплывашка."""
    bot, place, mid = show.origin(cb)
    n = callback_data.client_id
    ctx = dict(state=state, link=link, clock=clock, port=port)
    try:
        async with dialog.pressing(state, mid):
            await show.below(bot, db, place, await issue(link, clock, port, bot, await common.profile(link, n), new=False))
    except dialog.Taken:
        await cb.answer()                   # первое нажатие ещё выпускает код: оно и скажет исход
        return
    except RemoteError as e:
        unsure = errors.unsure(e)
        if unsure is not None:
            errors.note(e, unsure)
            await outcome.done_here(cb, db, (CARD, n), data, fail=errors.said(unsure), **ctx)
        elif errors.why(e) == ACTIVE:
            await outcome.done_here(cb, db, (CARD, n), data, fail=words.ACTIVE, **ctx)
        else:
            await errors.refused(cb, e, common.GONE)
        return
    await cb.answer(words.REISSUED)


def make_router() -> Router:
    router = Router(name="admin.profiles.invite")
    router.callback_query(ClientCB.filter(F.action == "regen_invite"))(on_regen)
    return router


__all__ = ["issue", "make_router"]
