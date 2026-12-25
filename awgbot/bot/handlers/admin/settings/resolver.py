"""resolver.py — «🔒 Свой резолвер»: что он даёт и три решения — переехать сейчас, при следующем переезде, не нужно. Те же
кнопки — у предложения при старте (`evt_dns_private_offered`): решение с уведомления открывает экран новым меню, кнопки
решений с уведомления снимаются.

«Переехать сейчас» записывает решение и открывает подготовку переезда: окно переезда берёт свой резолвер по записанному.
Переезд закрылся к нажатию — решение всё равно записано, причина — окном. DNS уже свой — экрану не о чем спрашивать:
открывается «🖥 Сервер AWG».
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Final

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery

from awgbot.agent.migration import api as migration_api
from awgbot.agent.migration.model import MigrationState
from awgbot.agent.resolver import api as resolver_api
from awgbot.agent.resolver.model import Decision, Users
from awgbot.bot import errors, outcome, screens, show
from awgbot.bot.agent import Link
from awgbot.bot.callbacks import SetCB
from awgbot.bot.handlers.admin.settings import common
from awgbot.bot.keyboards.settings import resolver as kb
from awgbot.bot.keyboards.settings import terms as sections
from awgbot.bot.reads import batch_ok
from awgbot.bot.settings import moving, section
from awgbot.bot.store import Db, nav
from awgbot.proto.errors import RemoteError
from awgbot.render.settings import resolver as words
from awgbot.render.settings import terms

SEC: Final = sections.RESOLVER
DECISIONS: Final[dict[str, Decision]] = {kb.NOW: "pending", kb.LATER: "pending", kb.NEVER: "dismissed"}
SAID: Final = {kb.LATER: words.LATER, kb.NEVER: words.NEVER}


@dataclass(frozen=True)
class Seen:
    """`reason` — почему переезд сейчас не начать; `server` — прочитанное для «🖥 Сервер AWG», когда DNS уже свой."""
    users: Users
    reason: str
    server: Any = None


async def _reason(link: Link, state: MigrationState) -> str:
    """Поколение спрашивается у службы хоста и только когда переезд идёт: иначе оно ничего не меняет."""
    if state.stage != "running":
        return moving.blocked(state, None)
    try:
        return moving.blocked(state, await link.of(migration_api.Api, "migration").generation())
    except RemoteError as e:
        errors.note(e, errors.kind_of(e))
        return moving.blocked(state, None)


async def _seen(link: Link) -> Seen:
    users, state = batch_ok(await link.batch(link.of(resolver_api.Api, "resolver").users.call(),
                                             link.of(migration_api.Api, "migration").state.call()), "")
    if users.mode == "private":
        return Seen(users, "", await section.of(sections.SERVER).seen(link))
    return Seen(users, await _reason(link, state))


def _parts(s: Seen, gateways: bool) -> screens.Parts:
    if s.server is not None:
        return section.of(sections.SERVER).parts(s.server, gateways)
    pending = s.users.decision == "pending"
    return (words.page(sections.path((sections.SERVER, terms.SERVER)), str(s.users.own),
                       kb.answers(can_move=not s.reason, pending=pending), pending=pending, reason=s.reason),
            common.under(gateways))


section.declare(section.Section(SEC, sections.kind(SEC), _seen, _parts))


async def on_decide(cb: CallbackQuery, callback_data: SetCB, state: FSMContext, db: Db, link: Link, **data: Any) -> None:
    key, reason = callback_data.key, ""
    if key == kb.NOW:
        reason = await _reason(link, await link.of(migration_api.Api, "migration").state())
    await link.of(resolver_api.Api, "resolver").decision_put(DECISIONS[key])
    await state.clear()
    _, place, mid = show.origin(cb)
    done = outcome.done_here if await db.run(nav.live, place) == mid else outcome.done_anew
    if key == kb.NOW and not reason:
        await done(cb, db, (sections.kind(sections.MOVE), 0), data, state=state, link=link)
        return
    await done(cb, db, (sections.kind(sections.SERVER), 0), data, toast=words.blocked_toast(reason) if reason else SAID[key],
               alert=bool(reason), mark=terms.WHOSE, state=state, link=link)


def make_router() -> Router:
    router = Router(name="admin.settings.resolver")
    router.callback_query(SetCB.filter((F.sec == SEC) & (F.act == "do") & F.key.in_(frozenset(DECISIONS))))(on_decide)
    return router


__all__ = ["make_router"]
