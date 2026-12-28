"""Карточка профиля — хозяин слоёв правки — в тестах раздела «👥 Профили» заглушкой: её четырнадцать чтений и слова
проверяют свои тесты (`test_form.py`, эталоны экранов), а здесь важно, что делают слои над ней.

    cards = install(monkeypatch)            # `awgbot.bot.profiles.card.seen` / `parts` подменены
    cards.seen = replace(cards.seen, sub=...)
    cards.plan.append(GONE)                 # следующее чтение карточки — «профиля нет»

Чтения слоя, которые обработчик добавляет к пачке карточки (`*extra`), уходят подставному агенту настоящей пачкой —
их ответы ложатся в `Seen.more`, как у настоящего `seen`. `read` — номера профилей и операции доп. чтений по порядку
каждого чтения карточки, `shown` — номера профилей, чью карточку собрали.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
from typing import Any, Final

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from awgbot.agent.blocks.model import Closure
from awgbot.agent.devices.model import Seat
from awgbot.agent.routing.model import Grant, Subject
from awgbot.agent.subscription.model import GraceState, Sub
from awgbot.agent.traffic.model import Flow, Usage
from awgbot.agent.users.model import NO_PROFILE, Profile
from awgbot.bot import reads
from awgbot.bot.profiles import card
from awgbot.proto.errors import RemoteError
from awgbot.proto.types import Bytes, Moment
from awgbot.render.textfmt import rich

P: Final = 3
START: Final = Moment("2026-09-15T12:00:00+05:00")
END: Final = Moment("2027-09-15T12:00:00+05:00")
PROFILE: Final = Profile(id=P, name="A", kind="owner", service=False, admin=False, state="active", participant=P,
                         device_limit=3, created_at="2026-09-01T12:00:00+05:00")
SUB: Final = Sub(profile=P, kind="year", start=START, end=END, end_shown=END, status="active", left_s=86400, warned=False,
                 grace=GraceState(used=False, debt_s=0, offer_days=0), pause=None, pause_balance=0, pause_used=0,
                 can_pause=False, can_resume=False)
ZERO: Final = Flow(rx=Bytes(0), tx=Bytes(0))
USAGE: Final = Usage(profile=P, limit=Bytes(0), bonus=Bytes(0), bonus_granted=False, month=ZERO, period=ZERO,
                     rf_month=ZERO, removed=ZERO, removed_gateways=ZERO, resets_at=Moment("2027-10-01T00:00:00+05:00"))
SEEN: Final = card.Seen(p=PROFILE, people=[], devices=[], lent=[], seat=Seat(profile=P, used=2, limit=3, free=True),
                        sub=SUB, usage=USAGE, per_device=[], closure=Closure(reasons=[], shown=[]), closed=[],
                        subject=Subject(profile=P, state="off", devices=[], lent=[], on=0, total=0),
                        grant=Grant(profile=P, allowed=False, implied=False), credit=None, progress=None,
                        more=[])
MARKUP: Final = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="c", callback_data="x:c")]])
TEXT: Final = rich.para("card")             # тело карточки — страница: слой ложится под неё, как на настоящую

GONE: Final = "gone"                        # шаги `plan`: профиля нет,
NONE: Final = "none"                        # карточки у профиля нет (администратор, служебный)


def gone() -> RemoteError:
    return RemoteError("failed", {"why": NO_PROFILE})


@dataclass
class Cards:
    seen: card.Seen = SEEN
    screen: tuple[str, Any] = (TEXT, MARKUP)
    plan: list[str | RemoteError] = field(default_factory=list)     # исходы следующих чтений; пусто — `seen`
    always: str | RemoteError | None = None                         # исход каждого чтения, когда план кончился
    read: list[tuple[int, tuple[str, ...]]] = field(default_factory=list)
    shown: list[int] = field(default_factory=list)

    async def fake_seen(self, link: Any, n: int, *extra: Any) -> card.Seen | None:
        self.read.append((int(n), tuple(c.op for c in extra)))
        step = self.plan.pop(0) if self.plan else self.always
        if step == GONE:
            raise gone()
        if isinstance(step, BaseException):
            raise step
        more = reads.batch_ok(await link.batch(*extra), NO_PROFILE) if extra else []
        if step == NONE:
            return None
        return replace(self.seen, p=replace(self.seen.p, id=int(n)), more=list(more))

    def fake_parts(self, clock: Any, s: card.Seen, *, arrows: bool, gateways: bool) -> tuple[str, Any]:
        self.shown.append(s.id)
        return self.screen


def install(monkeypatch: Any, **kw: Any) -> Cards:
    got = Cards(**kw)
    monkeypatch.setattr(card, "seen", got.fake_seen)
    monkeypatch.setattr(card, "parts", got.fake_parts)
    return got


_DATA: Final = re.compile(r'data="([^"]+)"')
_BODIES: Final = frozenset({"editMessageText", "sendMessage", "sendRichMessage"})


def body(m: Any) -> str:
    """Тело отправленного или правленого сообщения: богатое — его HTML, прочее — текст."""
    rich_message = getattr(m, "rich_message", None)
    return str(rich_message.html if rich_message is not None else getattr(m, "text", None) or "")


def bodies(s: Any) -> list[str]:
    """Тела всех показов по порядку (правки и новые сообщения)."""
    return [body(m) for m in s.tg.sent if m.__api_method__ in _BODIES]


def datas(html: str) -> list[str]:
    """Данные кнопок в тексте богатого сообщения по порядку."""
    return _DATA.findall(html)


_BUTTON: Final = re.compile(r'<tg-button type="callback_data"[^>]* data="([^"]+)">(.*?)</tg-button>', re.S)


def labels(html: str) -> list[tuple[str, str]]:
    """(данные, подпись) кнопок в тексте богатого сообщения по порядку; подпись — как её видит человек."""
    from html import unescape
    return [(d, unescape(t)) for d, t in _BUTTON.findall(html)]


def sub_of(**changes: Any) -> Sub:
    return replace(SUB, **changes)


__all__ = ["END", "GONE", "body", "bodies", "datas", "labels", "MARKUP", "NONE", "P", "PROFILE", "SEEN", "START", "SUB", "TEXT", "USAGE", "ZERO", "Cards",
           "gone", "install", "sub_of"]
