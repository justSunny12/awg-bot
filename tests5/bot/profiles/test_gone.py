"""«Профиля нет» у каждого входа раздела «👥 Профили» над подставным агентом: карточка, правка, имя, лимиты, период,
продление из карточки и из «Истекают», снятие паузы, новое приглашение, удаление и его подтверждение, нажатия
блокировки — одна и та же всплывашка из таблицы раздела, ни одного действия, экран на месте.

Цена ошибки: один и тот же пропавший профиль на одном экране — «не найден», на соседнем — внутренняя ошибка или
другие слова; нажатие на пропавший профиль зовёт действие.
"""
from __future__ import annotations

from typing import Any

import pytest

from awgbot.agent.blocks import api as blocks_api
from awgbot.agent.devices import api as devices_api
from awgbot.agent.people import api as people_api
from awgbot.agent.subscription import api as subscription_api
from awgbot.agent.traffic import api as traffic_api
from awgbot.agent.users import api as users_api
from awgbot.agent.users.model import NO_PROFILE
from awgbot.bot import routers
from awgbot.bot.callbacks import BlockCB, ClientCB
from awgbot.bot.handlers.admin.profiles import common
from awgbot.render.textfmt.atoms import toast_cap
from tests5.bot._agent import sockdir, until  # noqa: F401 — фикстура
from tests5.bot._entry import entry
from tests5.kit.tg import ok

UID, MID, P = 7, 500, 3
MODULES = {"users": (users_api.Api, ("get",)),
           "subscription": (subscription_api.Api, ("get", "extend_kinds", "kinds", "resume")),
           "devices": (devices_api.Api, ("seats", "list", "lent")), "traffic": (traffic_api.Api, ("month",)),
           "blocks": (blocks_api.Api, ("profile",)), "people": (people_api.Api, ("block", "unblock", "remove"))}
PRESSES: list[Any] = [ClientCB(action=a, client_id=P) for a in (
    "open", "edit", "edit_name", "edit_limit", "edit_traffic", "edit_period", "extend", "extend_exp", "resume_pause",
    "ntf_resume", "resume_pause_yes", "regen_invite", "delete", "delete_yes")] + [
    BlockCB(target="cli", action=a, ref=P, kind=k, days=-1) for a, k in (
        ("menu_block", ""), ("block", "notified"), ("menu_unblock", ""), ("unblock", "all"), ("cancel", ""))]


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


@pytest.mark.parametrize("data", PRESSES, ids=[d.pack() for d in PRESSES])
async def test_every_entry_of_the_section_says_the_one_toast_of_no_profile_and_acts_nothing(sockdir, data):
    async with entry(sockdir) as s:
        await _gone(s)
        dp = routers.make_dispatcher("server", link=s.link, port=s.port, db=s.db, show_main=s._show_main,
                                     gate=s.gate)
        await dp.feed_update(s.bot, s.presses(UID, data.pack(), mid=MID))
        assert [(m.__api_method__, m.text, m.show_alert) for m in s.tg.sent] == [
            ("answerCallbackQuery", toast_cap(common.GONE[NO_PROFILE]), True)]
        assert s.agent.keys == []
