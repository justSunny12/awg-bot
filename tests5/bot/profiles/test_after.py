"""Экран после удавшегося действия в разделе профилей — над подставным агентом: блокировка и снятие, оба пресета,
продление, снятие паузы — итог на свежей карточке на месте нажатого, всплывашкой; удаление — список профилей. Цель не
собралась (профиль пропал в ту же секунду, отказ чтения) — главная, исход сказан; не собралась и главная — остаётся
только исход: след словами всплывашки без кнопок, а у действий без следа — погасшее меню. Нового меню ниже нет ни у
одного. Частичное удаление — окно со словами о том, что осталось, на свежей карточке, вопрос закрыт; имена оставшихся
— из ответа агента, устройства не читаются ни до, ни после.

Цена ошибки: действие выполнено, а человек видит «Профиль не найден» или внутреннюю ошибку и повторяет его; кнопка
исполненного действия остаётся под следом; в чате два меню; частично удалённый профиль выглядит удалённым.
"""
from __future__ import annotations

from typing import Any

import pytest
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from awgbot.agent.blocks.model import Blocked
from awgbot.agent.devices import api as devices_api
from awgbot.agent.devices.model import Device
from awgbot.agent.people import api as people_api
from awgbot.agent.people.model import Kept, Removed
from awgbot.agent.subscription import api as subscription_api
from awgbot.agent.subscription.model import Credit, Extended, Resumed
from awgbot.agent.traffic import api as traffic_api
from awgbot.agent.traffic.model import LimitSet
from awgbot.agent.users import api as users_api
from awgbot.bot import dialog, routers
from awgbot.bot.callbacks import BlockCB, ClientCB, PeriodCB, PresetCB
from awgbot.bot.handlers import home
from awgbot.bot.handlers.admin.profiles import block, delete, listing, resume
from awgbot.bot.keyboards.profiles import edit as edit_kb
from awgbot.bot.keyboards.profiles import extend as extend_kb
from awgbot.bot.place import Place
from awgbot.bot.store import nav
from awgbot.proto.types import Bytes, Moment, Page
from awgbot.render.profiles import delete as delete_words
from awgbot.render.textfmt.atoms import toast_cap
from awgbot.render.textfmt import rich
from tests5.bot._agent import sockdir, until  # noqa: F401 — фикстура
from tests5.bot._entry import entry
from tests5.bot.profiles import _card
from tests5.kit.tg import ok

UID, MID, P = 7, 500, _card.P
END = _card.END
PROFILE = _card.PROFILE
MARKUP = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="x", callback_data="x:x")]])
MAIN = rich.para("main")
LIST = rich.para("list")


def _narrow(api: type, *names: str) -> type:
    return type(api.__name__, (), {"__module__": api.__module__, **{n: api.__dict__[n] for n in names}})


class Screens:
    """Цели и главная — заглушками: карточка (`cards`), список профилей и главная; `fail` — цели, которые не
    собираются, `main` — собирается ли главная; что собрали — по порядку."""

    def __init__(self, cards: _card.Cards) -> None:
        self.cards = cards
        self.fail: set[str] = set()
        self.main = True
        self.built: list[str] = []


@pytest.fixture
def screens(monkeypatch) -> Screens:
    got = Screens(_card.install(monkeypatch))

    async def listed(*_: Any, **__: Any) -> Any:
        if "list" in got.fail:
            raise RuntimeError("list")
        got.built.append("list")
        return LIST, MARKUP

    async def main(**_: Any) -> Any:
        if not got.main:
            return None
        got.built.append("main")
        return MAIN, MARKUP
    monkeypatch.setattr(listing, "parts", listed)
    monkeypatch.setattr(home, "MAINS", {"admin": main})
    return got


async def _section(s) -> dict[str, Any]:
    users = s.agent.module("users", _narrow(users_api.Api, "get", "limit_put"))
    users.answer("get", PROFILE).answer("limit_put", PROFILE)
    people = s.agent.module("people", _narrow(people_api.Api, "block", "unblock", "remove"))
    people.answer("block", Blocked(reasons=["admin_notified"], changed=True)).answer(
        "unblock", Blocked(reasons=[], changed=True)).answer("remove", Removed(done=True, kept=[], gone=[]))
    s.agent.module("subscription", _narrow(subscription_api.Api, "resume", "extend")).answer(
        "resume", Resumed(profile=P, days=0, end=END)).answer(
        "extend", Extended(end=END, credit=Credit(kind="month", before=0, after=0, cap=0, reason="none")))
    devices = s.agent.module("devices", _narrow(devices_api.Api, "list")).answer("list", Page(items=()))
    s.agent.module("traffic", _narrow(traffic_api.Api, "limit_profile_put")).answer(
        "limit_profile_put", LimitSet(limit=Bytes(0), opened=False))
    s.tg.on("editMessageText", ok(True))
    await s.db.run(nav.touch, Place(UID), MID)
    old = s.link.held()
    await s.agent.stop()
    await s.agent.start()
    await until(lambda: s.link.held() not in (None, old))
    return {"people": people, "devices": devices}


# кнопка действия → слой, который её показал
ACTS = {"block": (BlockCB(target="cli", action="block", ref=P, kind="notified", days=0).pack(), block.BLOCK),
        "unblock": (BlockCB(target="cli", action="unblock", ref=P, kind="all").pack(), block.UNBLOCK),
        "devs": (PresetCB(kind=edit_kb.DEVICES, ref=P, val=5).pack(), edit_kb.DEVICES),
        "traffic": (PresetCB(kind=edit_kb.TRAFFIC, ref=P, val=50).pack(), edit_kb.TRAFFIC),
        "extend": (PeriodCB(kind="month", ctx=extend_kb.EXTEND, ref=P, keep=1).pack(), extend_kb.EXTEND),
        "resume": (ClientCB(action="resume_pause_yes", client_id=P).pack(), resume.LIFT),
        "delete": (ClientCB(action="delete_yes", client_id=P).pack(), delete.DELETE)}
TARGET = {name: "list" if name == "delete" else "card" for name in ACTS}
TRACED = frozenset({"block", "unblock", "devs", "traffic", "resume"})      # не собралось ничего — след словами итога


def _dp(s) -> Any:
    return routers.make_dispatcher("server", link=s.link, port=s.port, db=s.db, show_main=s._show_main, gate=s.gate)


async def _press(s, dp, name: str) -> None:
    data, kind = ACTS[name]
    await dialog.opened(dp.fsm.get_context(bot=s.bot, chat_id=UID, user_id=UID), kind, P)
    await dp.feed_update(s.bot, s.presses(UID, data, mid=MID))


def _calls(s, name: str) -> list[Any]:
    return [m for m in s.tg.sent if m.__api_method__ == name]


@pytest.mark.parametrize("place", list(ACTS))
@pytest.mark.parametrize("built", ["target", "main", "nothing"])
async def test_in_place_the_target_then_the_main_then_only_the_outcome(sockdir, screens, place, built):
    async with entry(sockdir) as s:
        await _section(s)
        if built != "target":
            screens.fail.add(TARGET[place])
            screens.cards.always = _card.GONE                # профиль пропал в ту же секунду
        screens.main = built != "nothing"
        await _press(s, _dp(s), place)
        answers = _calls(s, "answerCallbackQuery")
        assert len(answers) == 1 and not answers[0].show_alert and answers[0].text, "исход не сказан всплывашкой"
        assert not [m for m in s.tg.sent if m.__api_method__.startswith("send")], "новое меню ниже"
        shown = _card.bodies(s)
        if built == "target":
            want = LIST if place == "delete" else _card.TEXT
            assert shown == [want] and (screens.built == ["list"] if place == "delete" else screens.cards.shown == [P])
        elif built == "main":
            assert shown == [MAIN] and screens.built == ["main"]
        elif place in TRACED:
            # кнопок исполненного действия нет: след словами итога без кнопок
            assert len(shown) == 1 and shown[0] not in (_card.TEXT, MAIN) and _calls(s, "editMessageText")[0].reply_markup is None
        else:
            # следа нет — меню гаснет: без кнопок, а не с кнопками исполненного действия
            gone = _calls(s, "editMessageText") + _calls(s, "editMessageReplyMarkup")
            assert gone and all(m.reply_markup is None for m in gone) and MAIN not in shown
        assert s.tg.names()[-1] == "answerCallbackQuery"


def _device(n: int, name: str) -> Device:
    return Device(id=n, profile=P, holder=None, name=name, address=f"192.0.2.{n}", iface="awg0", keyed=True,
                  gateway=False, foreign=False, handover=False, pair=None, twin_of=None, visible=True,
                  created_at=Moment("2026-09-01T12:00:00+05:00"))


async def test_a_partial_delete_is_the_window_on_a_fresh_card_with_the_kept_from_the_answer(sockdir, screens):
    """Имена оставшихся — из ответа `people.remove` и в его порядке: устройства не читаются ни до действия, ни после.
    Список устройств здесь подложен с другими именами — прочти его бот, в окне было бы не то. Вопрос закрыт: повтор
    — устаревшая кнопка."""
    async with entry(sockdir) as s:
        fakes = await _section(s)
        fakes["devices"].reset("list").answer("list", Page(items=(_device(1, "listed-one"), _device(2, "gone-two"))))
        kept = [Kept(device=2, name="zeta-two"), Kept(device=1, name="alpha-one")]
        fakes["people"].reset("remove").answer("remove", Removed(done=False, kept=kept, gone=[]))
        dp = _dp(s)
        await dialog.opened(dp.fsm.get_context(bot=s.bot, chat_id=UID, user_id=UID), delete.DELETE, P)
        await dp.feed_update(s.bot, s.presses(UID, ACTS["delete"][0], mid=MID))
        ops = [op for op, _ in s.agent.actors]
        assert "people.remove" in ops and "devices.list" not in ops
        answers = _calls(s, "answerCallbackQuery")
        assert [(a.text, a.show_alert) for a in answers] == [
            (toast_cap(delete_words.kept("", ["zeta-two", "alpha-one"])), True)]
        assert _card.bodies(s) == [_card.TEXT] and screens.cards.shown == [P] and screens.built == []
        data = await dp.fsm.get_context(bot=s.bot, chat_id=UID, user_id=UID).get_data()
        assert dialog.KEY not in data or not str(data[dialog.KEY]).startswith(delete.DELETE), "вопрос удаления жив"


async def test_a_whole_delete_reads_no_devices(sockdir, screens):
    """Удачное удаление называет только профиль и число снятых: устройства не читаются вовсе."""
    async with entry(sockdir) as s:
        await _section(s)
        await _press(s, _dp(s), "delete")
        ops = [op for op, _ in s.agent.actors]
        assert "devices.list" not in ops and ops[-1:] == ["people.remove"]
        assert screens.built == ["list"]
