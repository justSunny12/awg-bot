"""«Профиля нет» у каждого входа раздела «👥 Профили» над подставным агентом: карточка, имя, лимиты, период, продление
из карточки, из «🟡» и с главной, снятие паузы и её тумблер, новое приглашение, удаление, вопросы блокировки — одна и та
же всплывашка из таблицы раздела, ни одного действия, экран на месте. Кнопки действия (пресет лимита, срок продления,
«снять», «🗑 Удалить», блокировка и снятие) профиль заранее не читают: из открытого слоя они зовут действие, и «профиля
нет» приходит его отказом — той же всплывашкой.

Цена ошибки: один и тот же пропавший профиль на одном экране — «не найден», на соседнем — внутренняя ошибка или
другие слова; нажатие на пропавший профиль зовёт действие или рисует пустой слой.
"""
from __future__ import annotations

from typing import Any

import pytest

from awgbot.agent.people import api as people_api
from awgbot.agent.subscription import api as subscription_api
from awgbot.agent.traffic import api as traffic_api
from awgbot.agent.users import api as users_api
from awgbot.agent.users.model import NO_PROFILE
from awgbot.bot import dialog, routers
from awgbot.bot.callbacks import BlockCB, ClientCB, PeriodCB, PresetCB
from awgbot.bot.handlers.admin.profiles import block, delete, resume
from awgbot.bot.keyboards.profiles import edit as edit_kb
from awgbot.bot.keyboards.profiles import extend as extend_kb
from awgbot.bot.profiles.card import GONE
from awgbot.render.textfmt.atoms import toast_cap
from tests5.bot._agent import sockdir, until  # noqa: F401 — фикстура
from tests5.bot._entry import entry
from tests5.bot.profiles import _card
from tests5.kit.tg import ok

UID, MID, P = 7, 500, _card.P
MODULES = {"users": (users_api.Api, ("get", "invite", "limit_put")),
           "subscription": (subscription_api.Api, ("get", "extend_kinds", "kinds", "resume", "extend")),
           "traffic": (traffic_api.Api, ("limit_profile_put",)),
           "people": (people_api.Api, ("block", "unblock", "remove"))}
ENTRIES: list[Any] = [ClientCB(action=a, client_id=P) for a in (
    "open", "edit_name", "edit_limit", "edit_traffic", "edit_period", "extend", "extend_exp", "extend_main",
    "resume_pause", "ntf_resume", "regen_invite", "delete")] + [
    BlockCB(target="cli", action=a, ref=P, kind="", days=-1) for a in ("menu_block", "menu_unblock")]
# кнопка действия → слой, который её показал
ACTIONS: list[tuple[Any, str]] = [
    (PresetCB(kind=edit_kb.DEVICES, ref=P, val=5), edit_kb.DEVICES),
    (PresetCB(kind=edit_kb.TRAFFIC, ref=P, val=100), edit_kb.TRAFFIC),
    (PeriodCB(kind="month", ctx=extend_kb.EXTEND, ref=P, keep=1), extend_kb.EXTEND),
    (ClientCB(action="resume_pause_yes", client_id=P), resume.LIFT),
    (ClientCB(action="delete_yes", client_id=P), delete.DELETE),
    (BlockCB(target="cli", action="block", ref=P, kind="notified", days=-1), block.BLOCK),
    (BlockCB(target="cli", action="unblock", ref=P, kind="all", days=-1), block.UNBLOCK)]


def _narrow(api: type, *names: str) -> type:
    return type(api.__name__, (), {"__module__": api.__module__, **{n: api.__dict__[n] for n in names}})


async def _gone(s) -> None:
    """Подставной агент, у которого профиля нет: всякое чтение и действие раздела отказывает `no_profile`."""
    for module, (api, ops) in MODULES.items():
        fake = s.agent.module(module, _narrow(api, *ops))
        for op in ops:
            fake.refuse(op, "failed", {"why": NO_PROFILE})
    s.tg.on("editMessageText", ok(True))
    old = s.link.held()
    await s.agent.stop()
    await s.agent.start()
    await until(lambda: s.link.held() not in (None, old))


def _said(s) -> list[tuple[str, Any, Any]]:
    return [(m.__api_method__, m.text, m.show_alert) for m in s.tg.sent]


TOAST = [("answerCallbackQuery", toast_cap(GONE[NO_PROFILE]), True)]


@pytest.mark.parametrize("data", ENTRIES, ids=[d.pack() for d in ENTRIES])
async def test_every_entry_of_the_section_says_the_one_toast_of_no_profile_and_acts_nothing(sockdir, monkeypatch, data):
    _card.install(monkeypatch, always=_card.GONE)
    async with entry(sockdir) as s:
        await _gone(s)
        dp = routers.make_dispatcher("server", link=s.link, port=s.port, db=s.db, show_main=s._show_main,
                                     gate=s.gate)
        await dp.feed_update(s.bot, s.presses(UID, data.pack(), mid=MID))
        assert _said(s) == TOAST
        assert s.agent.keys == [] and s.main == []


@pytest.mark.parametrize("data,kind", ACTIONS, ids=[d.pack() for d, _ in ACTIONS])
async def test_an_action_of_an_open_layer_says_no_profile_by_its_own_refusal(sockdir, monkeypatch, data, kind):
    """Действие профиль заранее не читает: «профиля нет» — отказ самого действия, ровно одного, той же всплывашкой; слой
    после отказа не перерисовывается."""
    cards = _card.install(monkeypatch, always=_card.GONE)
    async with entry(sockdir) as s:
        await _gone(s)
        dp = routers.make_dispatcher("server", link=s.link, port=s.port, db=s.db, show_main=s._show_main,
                                     gate=s.gate)
        await dialog.opened(dp.fsm.get_context(bot=s.bot, chat_id=UID, user_id=UID), kind, P)
        await dp.feed_update(s.bot, s.presses(UID, data.pack(), mid=MID))
        assert _said(s) == TOAST
        # продление читает профиль ради имени в итоге — до действия; прочие зовут само действие
        assert len(s.agent.keys) == (0 if kind == extend_kb.EXTEND else 1)
        assert cards.shown == [] and s.main == []
