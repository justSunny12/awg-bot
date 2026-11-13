"""Объявление администратора на подставном агенте: обработчики роутера объявлений, макет Bot API,
хранилище бота во временном каталоге — без базы агента и службы хоста.

- экран выбора — перечень профилей и одна пачка (владельцы с привязками, сроки), все чтения — от
  нажавшего; ни одного действия агента;
- «С продлением» показывает только профили с адресом Telegram и снимает отметку с остальных;
- «Далее» без продления спрашивает адресатов набора одной пачкой поверх уже прочитанных кандидатов
  и говорит про «тех, с кем делятся», только когда среди адресатов есть держатели;
- с продлением и одними бессрочными — всплывашка «продлевать некого»;
- рассылка уходит по адресам Telegram, каждый один раз и не администратору; адресатов нет — «Некому
  отправлять» и главная следом;
- отказ агента в чтении не превращается в пустой экран: обработчик падает наверх.

Цена ошибки: экран, собранный не теми чтениями, показывает кнопки не тех профилей; держатель или
администратор получают не своё; отказ чтения выглядит как «профилей нет».
"""
from __future__ import annotations

import pytest

from awgbot.agent.identity.model import BindingRef
from awgbot.agent.subscription import model as sm
from awgbot.agent.users import model as um
from awgbot.bot import texts
from awgbot.bot.agent import AgentClient
from awgbot.bot.callbacks import BroadcastCB
from awgbot.bot.handlers.admin import broadcast as bc
from awgbot.bot.screens import bridge
from awgbot.bot.store import Store
from awgbot.common import config
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Page
from tests.botkit import Chat, dispatcher
from tests.fakeagent import MOMENT, FakeAgent, fill
from tests.fakeagent_samples import ADMIN_TG

pytestmark = pytest.mark.e2e

ACTOR = f"telegram:{ADMIN_TG}"
END = "2027-01-01T00:00:00+00:00"
MAIN = "ГЛАВНАЯ"


def _profile(pid: int, name: str, **kw) -> um.Profile:
    kw.setdefault("participant", 100 + pid)
    return fill(um.Profile, id=pid, name=name, kind="owner", state="active", device_limit=3, created_at=MOMENT, **kw)


def _tg(subject: int) -> list[BindingRef]:
    return [BindingRef(provider="telegram", subject=str(subject), label="", handle="")]


class Counting:
    def __init__(self, inner: FakeAgent) -> None:
        self.inner, self.trips = inner, []

    @property
    def via(self) -> str:
        return self.inner.via

    def call(self, method, params=None, **kw):
        self.trips.append(method)
        return self.inner.call(method, params, **kw)

    def call_batch(self, calls, **kw):
        self.trips.append(tuple(op for op, _p in calls))
        return self.inner.call_batch(calls, **kw)

    def hello(self, **kw):
        return self.inner.hello(**kw)


@pytest.fixture()
def fake():
    agent = FakeAgent("client")
    agent.answer("users.list", Page(items=(_profile(1, "Admin", admin=True), _profile(2, "Vera"), _profile(3, "Oleg"),
                                           _profile(4, "Pending", participant=None))))
    holders = {"on": False}

    def recipients(profiles, owners_only):
        out = [um.Recipient(participant=100 + p, owns=[p], holds=False, bindings=_tg(9000 + p))
               for p in profiles if p in (2, 3)]
        if not owners_only and holders["on"] and 2 in profiles:
            out += [um.Recipient(participant=300, owns=[], holds=True, bindings=_tg(9300)),
                    um.Recipient(participant=301, owns=[], holds=True, bindings=_tg(config.ADMIN_ID))]
        return out
    agent.answer("users.recipients", recipients)
    agent.answer("subscription.get", lambda profile: fill(sm.Sub, profile=profile, kind="year", start=MOMENT, end=END,
                                                          status="active"))
    agent.holders = holders
    return agent


@pytest.fixture()
def world(fake, tmp_path, monkeypatch):
    counting = Counting(fake)
    router = bc.router
    router._parent_router = None                     # роутер модульный: отцепить от диспетчера соседнего теста
    sent: list[list[int]] = []

    async def broadcast(bot, tg_ids, text, photos=(), by_tg=None):
        sent.append(list(tg_ids))
        return len(tg_ids), []

    async def main_parts(message, role):              # главную строит прежний слой — здесь его нет
        assert role == "admin"
        return MAIN, None
    monkeypatch.setattr(bc, "broadcast", broadcast)
    monkeypatch.setattr(bridge, "main_parts", main_parts)
    bc._last_broadcast_at.clear()
    dp = dispatcher(AgentClient.connect(counting), router, role="admin", store=Store(str(tmp_path / "ui.db")))
    return Chat(dp, ADMIN_TG), counting, sent


def _sent(chat: Chat) -> list[str]:
    return [c.body or "" for c in chat.calls if c.head.startswith(("+ send", "= edit"))]


def _labels(chat: Chat) -> list[str]:
    markup = [c.markup for c in chat.calls if c.markup is not None][-1]
    return [b.text for row in markup.inline_keyboard for b in row]


def _toasts(chat: Chat) -> list[str]:
    return [c.toast for c in chat.calls if c.toast]


def _trips(counting: Counting) -> list:
    return [t for t in counting.trips if t != "access.whoami"]


async def test_the_targets_screen_is_the_list_and_one_batch_from_the_presser(fake, world):
    chat, counting, _sent_ = world
    await chat.press(BroadcastCB(action="pick"))
    assert _trips(counting) == ["users.list", ("users.recipients",) + ("subscription.get",) * 3]
    assert {s.actor for s in fake.calls} == {ACTOR} and fake.acts == []
    labels = _labels(chat)
    assert any("Oleg" in t for t in labels) and any("Pending" in t for t in labels)
    assert not any("Admin" in t for t in labels), "профиль администратора — в выборе адресатов"


async def test_extend_shows_only_profiles_with_an_address(world):
    chat, _counting, _sent_ = world
    await chat.press(BroadcastCB(action="pick"))
    await chat.press(BroadcastCB(action="tgl", ref=4))
    await chat.press(BroadcastCB(action="ext"))
    labels = _labels(chat)
    assert not any("Pending" in t for t in labels), labels
    assert any("Vera" in t for t in labels)


async def test_next_asks_the_set_in_one_batch_over_the_candidates_already_read(world):
    chat, counting, _sent_ = world
    await chat.press(BroadcastCB(action="pick"))
    await chat.press(BroadcastCB(action="tgl", ref=2))
    counting.trips.clear()
    await chat.press(BroadcastCB(action="next"))
    assert _trips(counting) == ["users.list", ("users.recipients", "subscription.get", "subscription.get",
                                               "subscription.get"), ("users.recipients",)]
    assert "Текст для профиля" in _sent(chat)[-1]


@pytest.mark.parametrize("holders", [False, True])
async def test_the_preview_names_friends_only_when_holders_are_among_the_addressees(fake, world, holders):
    fake.holders["on"] = holders
    chat, _counting, _sent_ = world
    for press in (BroadcastCB(action="pick"), BroadcastCB(action="all"), BroadcastCB(action="next")):
        await chat.press(press)
    await chat.say("DUMMY")
    preview = _sent(chat)[-1]
    assert ("с кем они делятся устройствами" in preview) is holders, preview[:300]


async def test_next_with_days_and_only_unlimited_is_a_toast(fake, world):
    fake.answer("subscription.days_plan", [sm.DaysPlan(profile=2, old_end=None, new_end=None, from_now=False,
                                                       unlimited=True)])
    chat, _counting, _sent_ = world
    await chat.press(BroadcastCB(action="pick"))
    await chat.press(BroadcastCB(action="ext"))
    await chat.press(BroadcastCB(action="tgl", ref=2))
    await chat.press(BroadcastCB(action="next"))
    assert _toasts(chat)[-1] == texts.BROADCAST_ALL_UNLIMITED


async def test_the_announcement_goes_to_each_address_once_and_not_to_the_admin(fake, world):
    fake.holders["on"] = True
    chat, _counting, sent = world
    await chat.press(BroadcastCB(action="pick"))
    await chat.press(BroadcastCB(action="all"))
    await chat.press(BroadcastCB(action="next"))
    await chat.say("DUMMY")
    assert "3 адресата" in _sent(chat)[-1], _sent(chat)[-1][:200]
    await chat.press(BroadcastCB(action="send"))
    assert sent == [[9002, 9003, 9300]]
    assert fake.acts == []
    assert _sent(chat)[-1] == MAIN, "главная после рассылки не пришла"


async def test_nobody_to_send_to_is_said_and_the_main_screen_follows(fake, world):
    fake.answer("users.recipients", lambda profiles, owners_only: [])
    chat, _counting, sent = world
    await chat.press(BroadcastCB(action="pick"))
    await chat.press(BroadcastCB(action="tgl", ref=4))
    from awgbot.bot.states import Broadcast
    state = chat.dp.fsm.get_context(chat.bot, chat_id=ADMIN_TG, user_id=ADMIN_TG)
    await state.set_state(Broadcast.text)
    await state.update_data(text="DUMMY")
    await chat.press(BroadcastCB(action="send"))
    assert sent == []
    bodies = _sent(chat)
    assert bodies[-2].startswith("Некому отправлять") and bodies[-1] == MAIN


async def test_a_refused_read_is_not_an_empty_screen(fake, world):
    fake.refuse("users.list", "denied", {"why": "role"})
    chat, _counting, _sent_ = world
    with pytest.raises(ApiError):
        await chat.press(BroadcastCB(action="pick"))
    assert texts.BROADCAST_NO_PROFILES not in _sent(chat), "отказ агента показан как «профилей нет»"
