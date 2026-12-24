"""invite.py — приглашение профиля у администратора: экран со ссылкой `t.me/<бот>?start=<код>` новым сообщением и
«🔁 Новое приглашение» из карточки ждущего профиля.

Код выпускает только `users.invite` — и для только что заведённого профиля, и для перевыпуска (прежний гаснет).
Код второй раз не показать: повтор доставки нажатия получает «код уже выдан» — слова входа, карточка остаётся;
сам бот не перевыпускает (прежний код, скорее всего, уже в чате). Всё, что нужно экрану, берётся до выпуска —
предел трафика, конец подписки и имя бота (нет его у порта — у самого бота, ответ `getMe` aiogram держит у себя):
отказ после выпуска потерял бы показанный один раз код, а ссылка без имени бота его бы не донесла. Ждёт ли
профиль приглашения — решает агент (`failed{active}`), бот лишь переводит отказ в слова; карточка, с которой нажали,
устарела (профиль уже вошёл) — после всплывашки на её месте свежая, без «🔁».

Перевыпуск гасит прежний код: два нажатия выпустили бы два, и показанный первым был бы мёртв. Поэтому нажатое
сообщение берётся до чтений (`dialog.pressing`): второе нажатие того же сообщения — ответ устаревшей кнопки. Ответа
на выпуск нет (нет в срок, оборвано) — вышел ли код, неизвестно: на месте нажатого — карточка, прочитанная заново, с
итогом «⚠️ …»; её «🔁» выпустит новый.
"""
from __future__ import annotations

from typing import Any, Final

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
from awgbot.bot import dialog, errors, links, outcome, reads, screens, show
from awgbot.bot.agent import Link
from awgbot.bot.callbacks import ClientCB
from awgbot.bot.handlers.admin.profiles import common
from awgbot.bot.keyboards.profiles.invite import invite_menu
from awgbot.bot.store import Db
from awgbot.proto.errors import RemoteError
from awgbot.render.clock import Clock
from awgbot.render.profiles import invite as words
from awgbot.render.textfmt.atoms import toast_cap

WORDS: Final = {**common.GONE, ACTIVE: words.ACTIVE}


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
    """«🔁 Новое приглашение»: всплывашка, нажатое прочь, приглашение новым сообщением внизу."""
    bot, place, pressed = show.origin(cb)
    n = callback_data.client_id
    ctx = dict(state=state, link=link, clock=clock, port=port)
    try:
        async with dialog.pressing(state, pressed) as taken:
            p = await common.profile(link, n)
            shown = await issue(link, clock, port, bot, p, new=False)
            taken.seal()
    except dialog.Taken:
        await cb.answer()                   # первое нажатие ещё выпускает код: оно и скажет исход
        return
    except RemoteError as e:
        unsure = errors.unsure(e)
        if unsure is not None:
            errors.note(e, unsure)
            await outcome.done_here(cb, db, ("cl", n), data, note=errors.line(unsure), **ctx)
            return
        if errors.why(e) == ACTIVE:
            await cb.answer(toast_cap(words.ACTIVE), show_alert=True)
            fresh = await screens.render("cl", n, data, place=place, db=db, **ctx)
            if fresh is not None:
                await show.edit(cb, db, *fresh)
            return
        await errors.refused(cb, e, WORDS)
        return
    await cb.answer(words.REISSUED)
    await show.drop_message(cb, db)
    await show.send_menu_to(bot, db, place, *shown)


def make_router() -> Router:
    router = Router(name="admin.profiles.invite")
    router.callback_query(ClientCB.filter(F.action == "regen_invite"))(on_regen)
    return router


__all__ = ["issue", "make_router"]
