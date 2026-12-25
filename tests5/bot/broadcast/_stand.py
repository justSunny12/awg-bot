"""Стенд раздела «Объявление» над подставным агентом: администратор, владельцы Ксюша (3), Боря (4), не предъявивший
приглашение Петя (5), держатель-гость (6, не в списке), бессрочный Вечный (7); участники — с привязкой Telegram,
писавшей этому боту (чат = 1000 + номер участника), у Бори — привязка, писавшая прежнему боту (адрес не узнать).

    async with entry(sockdir, WHO) as s:
        fakes = await section(s)
        dp = dispatcher(s)
        await press(s, dp, BroadcastCB(action="pick"))
"""
from __future__ import annotations

import itertools
from dataclasses import dataclass, replace
from typing import Any, Iterable

from aiogram import Bot
from aiogram.filters.callback_data import CallbackData
from aiogram.fsm.context import FSMContext
from aiogram.methods import TelegramMethod

from awgbot.agent.identity.model import Binding, Participant
from awgbot.agent.people import api as people_api
from awgbot.agent.people.model import Recipient
from awgbot.agent.subscription import api as subscription_api
from awgbot.agent.subscription.model import DaysAdded, DaysPlan, GraceState, Sub
from awgbot.agent.users import api as users_api
from awgbot.agent.users.model import Profile
from awgbot.bot import routers
from awgbot.bot.place import Place
from awgbot.bot.store import nav
from awgbot.proto.types import Moment, Page
from awgbot.render import chat
from awgbot.render.textfmt import rich
from tests5.bot._agent import until
from tests5.bot._entry import BOT_ID, Stand, admin
from tests5.kit.tg import Tg, forbidden, ok

UID, MID = 7, 500
WHO = admin(UID)
MAIN = rich.para("main admin")
KS, BR, PT, GUEST, FOREVER = 3, 4, 5, 6, 7
AT = Moment("2026-09-01T12:00:00+05:00")
END = Moment("2026-12-15T12:00:00+05:00")
NEW_END = Moment("2026-12-22T12:00:00+05:00")


def _profile(n: int, name: str, *, kind: str = "owner", state: str = "active", admin_: bool = False) -> Profile:
    return Profile(id=n, name=name, kind=kind, service=False, admin=admin_, state=state,
                   participant=10 * n if state == "active" else None, device_limit=3, created_at=AT)


PROFILES = (_profile(2, "Admin", admin_=True), _profile(BR, "Боря"), _profile(KS, "Ксюша"),
            _profile(PT, "Петя", state="pending"), _profile(GUEST, "Гость", kind="guest"), _profile(FOREVER, "Вечный"))
OWNERS = [BR, KS, PT, FOREVER]                         # кандидаты в адресаты по порядку списка
SUB = Sub(profile=KS, kind="month", start=AT, end=END, end_shown=END, status="active", left_s=86400, warned=False,
          grace=GraceState(used=False, debt_s=0, offer_days=0), pause=None, pause_balance=0, pause_used=0,
          can_pause=False, can_resume=False)


def plan(profile: int, days: int) -> DaysPlan:
    if profile == FOREVER:
        return DaysPlan(profile=profile, old_end=None, new_end=None, from_now=False, unlimited=True)
    return DaysPlan(profile=profile, old_end=END, new_end=NEW_END, from_now=False, unlimited=False)


def chat_of(participant: int) -> int:
    return 1000 + participant


def _binding(participant: int) -> Binding:
    # Боря писал прежнему боту: этому написать нельзя — адрес «не узнать»
    seen = "telegram:1" if participant == 10 * BR else f"telegram:{BOT_ID}"
    return Binding(provider="telegram", subject=str(chat_of(participant)), label="", handle="", seen_at=AT,
                   seen_by=seen, created_at=AT)


def recipients(profiles: Iterable[int], owners_only: bool = False) -> list[Recipient]:
    """Владельцы отмеченных предъявивших профилей и, кроме `owners_only`, держатель устройства Ксюши (участник 60)."""
    want = set(profiles)
    out = [Recipient(participant=10 * p, owns=[p], holds=False, bindings=[]) for p in (BR, KS, FOREVER) if p in want]
    if KS in want and not owners_only:
        out.append(Recipient(participant=60, owns=[], holds=True, bindings=[]))
    return out


def _narrow(api: type, *names: str) -> type:
    return type(api.__name__, (), {"__module__": api.__module__, **{n: api.__dict__[n] for n in names}})


@dataclass
class Section:
    users: Any
    sub: Any
    people: Any
    identity: Any


SENDS = ("sendMessage", "sendRichMessage", "sendPhoto", "sendMediaGroup")
_mids = itertools.count(9000)


def delivering(blocked: frozenset[int] = frozenset()) -> Any:
    """Ответ Telegram на отправку: сообщение в чат; чат из `blocked` заблокировал бота."""
    async def reply(tg: Tg, bot: Bot, method: TelegramMethod[Any]) -> Any:
        target = int(getattr(method, "chat_id", 0) or 0)
        if target in blocked:
            return await forbidden()(tg, bot, method)
        one = {"message_id": next(_mids), "date": 1, "chat": {"id": target, "type": "private"}, "text": "x"}
        if method.__api_method__ == "sendMediaGroup":
            return await ok([one for _ in getattr(method, "media", ())])(tg, bot, method)
        return await ok(one)(tg, bot, method)
    return reply


async def section(s: Stand, *, blocked: frozenset[int] = frozenset()) -> Section:
    users = s.agent.module("users", _narrow(users_api.Api, "list"))
    users.answer("list", Page(items=PROFILES, next=None))
    sub = s.agent.module("subscription", _narrow(subscription_api.Api, "list", "days_plan", "days_add"))
    sub.answer_with("list", lambda profiles=None: [replace(SUB, profile=p, kind="never", end=None, end_shown=None)
                                                   if p == FOREVER else replace(SUB, profile=p) for p in profiles or ()])
    sub.answer_with("days_plan", lambda profiles, days: [plan(p, days) for p in profiles if p != PT])
    sub.answer_with("days_add", lambda profiles, days: DaysAdded(plan=[plan(p, days) for p in profiles if p != PT]))
    people = s.agent.module("people", _narrow(people_api.Api, "recipients"))
    people.answer_with("recipients", recipients)
    # модуль `identity` стенд уже завёл (приветствие, метки): второй с теми же операциями диспетчер не примет
    identity = s.identity
    identity.answer_with("get", lambda participant: Participant(id=participant, name="", roles=[],
                                                                bindings=[_binding(participant)], chat=None))
    for method in ("editMessageText", "deleteMessage", "deleteMessages", "editMessageReplyMarkup",
                   "answerCallbackQuery"):
        s.tg.on(method, ok(True))
    for method in SENDS:
        s.tg.reset(method).on(method, delivering(blocked))
    await s.db.run(nav.touch, Place(UID), MID)            # нажимают живое меню: ввод правит его же
    old = s.link.held()
    await s.agent.stop()
    await s.agent.start()
    await until(lambda: s.link.held() not in (None, old))
    return Section(users=users, sub=sub, people=people, identity=identity)


def dispatcher(s: Stand) -> Any:
    return routers.make_dispatcher("server", link=s.link, port=s.port, db=s.db, show_main=s._show_main, gate=s.gate)


def fsm(s: Stand, dp: Any) -> FSMContext:
    return dp.fsm.get_context(bot=s.bot, chat_id=UID, user_id=UID)


async def press(s: Stand, dp: Any, data: CallbackData | str, mid: int = MID) -> None:
    await dp.feed_update(s.bot, s.presses(UID, data if isinstance(data, str) else data.pack(), mid=mid))


async def say(s: Stand, dp: Any, text: str | None, extra: dict[str, Any] | None = None) -> None:
    await dp.feed_update(s.bot, s.says(UID, text, extra=extra))


def calls(s: Stand, method: str) -> list[Any]:
    return [m for m in s.tg.sent if m.__api_method__ == method]


def body(m: Any) -> str:
    """Тело сообщения или правки: богатое или обычное."""
    page = getattr(m, "rich_message", None)
    return str(page.html if page is not None else getattr(m, "text", "") or "")


def shown(s: Stand) -> list[str]:
    """Что видел администратор: тела сообщений и правок по порядку."""
    return [body(m) for m in s.tg.sent if m.__api_method__ in ("sendMessage", "sendRichMessage", "editMessageText")
            and int(getattr(m, "chat_id", 0)) == UID]


async def live(s: Stand) -> int | None:
    return await s.db.run(nav.live, Place(UID))


def gone(s: Stand) -> list[int]:
    """Удалённые сообщения."""
    return [i for m in calls(s, "deleteMessages") for i in m.message_ids] + [m.message_id for m in calls(s, "deleteMessage")]


def answers(s: Stand) -> list[tuple[str | None, bool | None]]:
    return [(m.text, m.show_alert) for m in calls(s, "answerCallbackQuery")]


def to(s: Stand, chat_id: int) -> list[Any]:
    """Отправленное в чат адресата."""
    return [m for m in s.tg.sent if m.__api_method__.startswith("send") and int(getattr(m, "chat_id", 0)) == chat_id]


def stale_said(s: Stand) -> bool:
    return chat.STALE_MENU in [t for t, _ in answers(s)]


__all__ = ["BR", "END", "FOREVER", "GUEST", "KS", "MAIN", "MID", "NEW_END", "OWNERS", "PT", "SENDS", "UID", "WHO", "answers",
           "body", "calls", "chat_of", "dispatcher", "fsm", "gone", "live", "plan", "press", "recipients", "say", "section", "shown",
           "stale_said", "to"]
