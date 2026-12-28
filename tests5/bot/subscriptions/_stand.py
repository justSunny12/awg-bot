"""Стенд раздела «💳 Подписка» пользователя над подставным агентом: пользователь с активным своим профилем
(`Who.profile`, слово маршрута `client`), подставные модули чтений экрана подписки, паузы, снятия, отсрочки и выхода письмом,
главная пользователя — заглушкой.

    async with entry(sockdir, WHO) as s:
        fakes = await section(s)
        dp = dispatcher(s)
        await press(s, dp, PauseCB(action="ask", ref=P))

Подписку агент отдаёт по функции `Section.current`: тест меняет её, когда «после действия» подписка другая.
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Any, Callable

from aiogram.filters.callback_data import CallbackData
from aiogram.fsm.context import FSMContext

from awgbot.agent.access.model import Who
from awgbot.agent.blocks import api as blocks_api
from awgbot.agent.blocks.model import Closure
from awgbot.agent.devices import api as devices_api
from awgbot.agent.devices.model import Seat
from awgbot.agent.notify.mail import api as mail_api
from awgbot.agent.notify.mail.model import ResumeWhere
from awgbot.agent.routing import api as routing_api
from awgbot.agent.routing.model import Subject
from awgbot.agent.subscription import api as subscription_api
from awgbot.agent.subscription.model import GraceState, GraceTaken, Pause, Paused, Resumed, Rules, Sub
from awgbot.agent.traffic import api as traffic_api
from awgbot.agent.traffic.model import Flow, Usage
from awgbot.bot import routers
from awgbot.bot.callbacks import Menu
from awgbot.bot.handlers.client.subscriptions import common
from awgbot.bot.place import Place
from awgbot.bot.store import nav
from awgbot.proto.types import Bytes, Moment
from awgbot.render import chat
from awgbot.render.textfmt import rich
from awgbot.render.textfmt.atoms import fail
from tests5.bot._agent import until
from tests5.bot._entry import Stand
from tests5.kit.tg import ok

UID, MID, P = 7, 500, 3
ME = f"telegram:{UID}"
WHO = Who(actor=ME, participant=UID, roles=["user"], profile=P, holder=None, held=[], name="", state="active")
START = Moment("2026-10-15T12:00:00+05:00")
END = Moment("2026-12-15T12:00:00+05:00")
UNTIL = Moment("2026-11-08T17:00:00+05:00")
MAIN = rich.para("main client")
# можно поставить паузу: срок идёт, на счету 20 дней
OPEN = Sub(profile=P, kind="month", start=START, end=END, end_shown=END, status="active", left_s=86400 * 44,
           warned=False, grace=GraceState(used=False, debt_s=0, offer_days=0), pause=None, pause_balance=20,
           pause_used=0, can_pause=True, can_resume=False)
# своя пауза идёт: снять можно
PAUSED_SUB = replace(OPEN, pause=Pause(mode="user", since=Moment("2026-11-01T12:00:00+05:00"), reserved_days=7,
                                       until=UNTIL, frozen_s=0), can_pause=False, can_resume=True)
RULES = Rules(pause_month_days=3, pause_total_days=30, grace_days=7)
NIL = Flow(rx=Bytes(0), tx=Bytes(0))
USAGE = Usage(profile=P, limit=Bytes(0), bonus=Bytes(0), bonus_granted=False, month=NIL, period=NIL, rf_month=NIL, removed=NIL, removed_gateways=NIL,
              resets_at=Moment("2026-12-01T00:00:00+05:00"))
SEAT = Seat(profile=P, used=1, limit=3, free=True)
CLOSURE = Closure(reasons=[], shown=[])
SUBJECT = Subject(profile=P, state="off", devices=[], lent=[], on=0, total=0)
DONE = Paused(reserved_days=7, until=UNTIL)
LIFTED = Resumed(profile=P, days=2, end=END)
GRACE = GraceTaken(until=Moment("2026-12-22T12:00:00+05:00"), days=7)
CODE = "DUMMYCODE"
BOX = "box@example.org"
WHERE_OFF = ResumeWhere(enabled=False, address="")
WHERE_ON = ResumeWhere(enabled=True, address=BOX)


def _narrow(api: type, *names: str) -> type:
    return type(api.__name__, (), {"__module__": api.__module__, **{n: api.__dict__[n] for n in names}})


@dataclass
class Section:
    """Подставные модули раздела; `sub` — что отдаёт `subscription.get` сейчас."""
    sub: Any
    mail: Any
    others: dict[str, Any] = field(default_factory=dict)
    current: Callable[[], Sub] = lambda: OPEN


async def section(s: Stand, *, where: ResumeWhere = WHERE_OFF) -> Section:
    sub = s.agent.module("subscription", _narrow(subscription_api.Api, "get", "rules", "pause", "resume",
                                                  "resume_code", "grace_take"))
    got = Section(sub=sub, mail=None)
    sub.answer_with("get", lambda profile: got.current()).answer("rules", RULES).answer("pause", DONE)
    sub.answer("resume", LIFTED).answer("resume_code", CODE).answer("grace_take", GRACE)
    got.mail = s.agent.module("notify.mail", _narrow(mail_api.Api, "resume_where")).answer("resume_where", where)
    got.others["traffic"] = s.agent.module("traffic", _narrow(traffic_api.Api, "month")).answer("month", USAGE)
    got.others["devices"] = s.agent.module("devices", _narrow(devices_api.Api, "seats")).answer("seats", SEAT)
    got.others["blocks"] = s.agent.module("blocks", _narrow(blocks_api.Api, "profile")).answer("profile", CLOSURE)
    got.others["routing"] = s.agent.module("routing", _narrow(routing_api.Api, "subject")).answer("subject", SUBJECT)
    s.tg.on("editMessageText", ok(True))
    nav.touch(s.db, Place(UID), MID)                            # нажимают живое меню: слой ложится на него, а не новым
    old = s.link.held()
    await s.agent.stop()
    await s.agent.start()
    await until(lambda: s.link.held() not in (None, old))
    return got


def dispatcher(s: Stand) -> Any:
    return routers.make_dispatcher("server", link=s.link, port=s.port, db=s.db, show_main=s._show_main, gate=s.gate)


def fsm(s: Stand, dp: Any) -> FSMContext:
    return dp.fsm.get_context(bot=s.bot, chat_id=UID, user_id=UID)


async def press(s: Stand, dp: Any, data: CallbackData | str, mid: int = MID) -> None:
    await dp.feed_update(s.bot, s.presses(UID, data if isinstance(data, str) else data.pack(), mid=mid))


async def say(s: Stand, dp: Any, text: str) -> None:
    await dp.feed_update(s.bot, s.says(UID, text))


def calls(s: Stand, method: str) -> list[Any]:
    return [m for m in s.tg.sent if m.__api_method__ == method]


def answers(s: Stand) -> list[tuple[str | None, bool | None]]:
    """Ответы на нажатия: (текст всплывашки, окном ли)."""
    return [(m.text, m.show_alert) for m in calls(s, "answerCallbackQuery")]


def _html(m: Any) -> str:
    return m.text if getattr(m, "rich_message", None) is None else m.rich_message.html


def edits(s: Stand) -> list[str]:
    """Тела правок: текст или HTML богатого сообщения."""
    return [_html(m) for m in calls(s, "editMessageText")]


def sent(s: Stand) -> list[str]:
    """Тела новых сообщений, обычных и богатых, по порядку."""
    return [_html(m) for m in s.tg.sent if m.__api_method__ in ("sendMessage", "sendRichMessage")]


def refused(card: str, why: str, *again: str) -> str:
    """Экран подписки с отказом слоем: с подсказкой `again` ввод жив, без неё — «Закрыть»."""
    label = chat.CANCEL if again else chat.CLOSE
    return rich.layered(card, rich.para(fail(why)), *again, rich.row(rich.button(label, common.CANCEL.pack())))


def stale_said(s: Stand) -> bool:
    """Ответ устаревшей кнопки: всплывашка каркаса и главная новым сообщением."""
    return chat.STALE_MENU in [t for t, _ in answers(s)] and [p.chat for p, _ in s.main] == [UID]


async def card_now(s: Stand, dp: Any) -> str:
    """Экран подписки, каким его сейчас показывает «💳 Подписка» панели; журнал Telegram после — чистый. Нажатие
    закрывает диалог — память диалога возвращается прежней, чтобы проверки после видели её такой, какой её оставил
    проверяемый обработчик."""
    ctx = fsm(s, dp)
    kept_state, kept_data = await ctx.get_state(), await ctx.get_data()
    s.tg.sent.clear()
    await press(s, dp, Menu(action="info"))
    shown = edits(s)
    assert len(shown) == 1, f"«💳 Подписка» главной должна нарисовать экран: {shown}"
    s.tg.sent.clear()
    await ctx.set_state(kept_state)
    await ctx.set_data(kept_data)
    return shown[0]


def ops(s: Stand, *names: str) -> list[str]:
    """Операции агента по порядку прихода (только названные)."""
    return [op for op, _ in s.agent.actors if op in names]


__all__ = ["BOX", "CLOSURE", "CODE", "DONE", "END", "GRACE", "LIFTED", "MAIN", "ME", "MID", "OPEN", "P",
           "PAUSED_SUB", "RULES", "START", "Section", "UID", "UNTIL", "USAGE", "WHERE_OFF", "WHERE_ON", "WHO",
           "answers", "calls", "card_now", "dispatcher", "edits", "fsm", "ops", "press", "refused", "say", "section",
           "sent", "stale_said"]
