"""Панель под сообщением-местом (`bot/keyboards/bar.py`) и тихий ответ на нажатие текущего раздела в его корне.

Цена ошибки: администратор без шлюзов видит вход к ним в панели (или с ними — не видит); панель ведёт не туда,
куда прежние входы разделов; нажатие раздела, в корне которого стоишь, правит экран тем же содержимым (Telegram
отвергает) или падает в «устаревшую кнопку»; незнакомец получает панель.
"""
from __future__ import annotations

import pytest
from aiogram.types import InlineKeyboardMarkup

from awgbot.bot import routers
from awgbot.bot.keyboards import admin as admin_kb
from awgbot.bot.keyboards import client as client_kb
from awgbot.bot.keyboards import friend as friend_kb
from awgbot.bot.keyboards.bar import HERE, bar
from awgbot.bot.callbacks import FriendCB, Menu, SetCB
from awgbot.bot.middleware import ACTIVATION, ADMIN, CLIENT, INVITED
from awgbot.render import bar as words
from awgbot.render.panel import admin as aw
from awgbot.render.panel import client as cw
from tests5.bot._agent import sockdir  # noqa: F401 — фикстура
from tests5.bot._entry import admin, entry, who
from tests5.kit.tg import ok

UID = 7
MAIN, CLIENTS, RT, ROOT = Menu(action="main"), Menu(action="clients"), SetCB(sec="rt"), SetCB(sec="root")
INFO, DEVICES, HOLDER, LIST = Menu(action="info"), Menu(action="devices"), FriendCB(action="refresh"), FriendCB(action="list")
icon = words.icon


def shown(kb: InlineKeyboardMarkup | None) -> list[tuple[str, str | None]]:
    assert kb is not None and len(kb.inline_keyboard) == 1, "панель — один ряд"
    return [(b.text, b.callback_data) for b in kb.inline_keyboard[0]]


def here(label: str) -> str:
    return words.HERE + label


@pytest.mark.parametrize("role, gateways, section, items", [
    (ADMIN, False, "home", [(here(words.HOME), MAIN), (aw.PROFILES, CLIENTS), (icon(aw.SETTINGS), ROOT)]),
    (ADMIN, False, "profiles", [(words.HOME, MAIN), (here(aw.PROFILES), CLIENTS), (icon(aw.SETTINGS), ROOT)]),
    (ADMIN, True, "gateways", [(words.HOME, MAIN), (icon(aw.PROFILES), CLIENTS), (here(icon(aw.GATEWAYS)), RT),
                               (icon(aw.SETTINGS), ROOT)]),
    (ADMIN, True, "settings", [(words.HOME, MAIN), (icon(aw.PROFILES), CLIENTS), (icon(aw.GATEWAYS), RT),
                               (here(icon(aw.SETTINGS)), ROOT)]),
    (CLIENT, False, "devices", [(words.HOME, MAIN), (cw.SUBSCRIPTION, INFO), (here(icon(cw.DEVICES)), DEVICES)]),
    (CLIENT, True, "subscription", [(words.HOME, MAIN), (here(cw.SUBSCRIPTION), INFO), (icon(cw.DEVICES), DEVICES)]),
    (INVITED, True, "home", [(here(words.HOME), HOLDER), (cw.DEVICES, LIST)]),
    (INVITED, False, "devices", [(words.HOME, HOLDER), (here(cw.DEVICES), LIST)]),
], ids=["admin-home", "admin-profiles", "admin-gw-gateways", "admin-gw-settings", "user-devices", "user-subscription",
        "holder-home", "holder-devices"])
def test_the_items_follow_the_role_and_the_gateways_and_mark_the_section(role, gateways, section, items):
    assert shown(bar(role, section, gateways=gateways, at_root=False)) == [(t, d.pack()) for t, d in items]


def test_the_items_lead_where_the_old_entries_of_the_sections_lead():
    old = {b.callback_data for kb in (admin_kb.admin_main(rf_visible=False, profile=1),
                                      client_kb.client_main(has_devices=True, rf_visible=False, expired=False,
                                                            profile=1, can_add=True),
                                      friend_kb.holder_main(has_devices=True, rf_visible=False, profile=1))
           for line in kb.inline_keyboard for b in line}
    homes = {MAIN.pack(), HOLDER.pack()}                  # главная — прежним «⬅️ В меню» своей роли
    for role in (ADMIN, CLIENT, INVITED):
        for _, data in shown(bar(role, "home", gateways=True, at_root=False)):
            assert data in old | homes, (role, data)


@pytest.mark.parametrize("role, section", [(ADMIN, "home"), (ADMIN, "profiles"), (ADMIN, "settings"),
                                           (CLIENT, "subscription"), (INVITED, "devices")])
def test_the_section_in_its_root_answers_quietly_and_the_rest_keep_their_entries(role, section):
    deep = shown(bar(role, section, gateways=False, at_root=False))
    root = shown(bar(role, section, gateways=False, at_root=True))
    changed = [(a, b) for a, b in zip(deep, root) if a != b]
    assert len(changed) == 1 and changed[0][1] == (changed[0][0][0], HERE.pack())
    assert changed[0][0][0].startswith(words.HERE)


@pytest.mark.parametrize("at_root", [False, True])
def test_without_gateways_their_screen_stands_under_the_settings(at_root):
    assert shown(bar(ADMIN, "gateways", gateways=False, at_root=at_root)) == \
        [(words.HOME, MAIN.pack()), (aw.PROFILES, CLIENTS.pack()), (here(icon(aw.SETTINGS)), ROOT.pack())]


@pytest.mark.parametrize("role", [None, "", ACTIVATION, "nobody"])
def test_a_stranger_has_no_panel(role):
    assert bar(role, "home", gateways=True, at_root=True) is None


@pytest.mark.parametrize("role, section", [(ADMIN, "subscription"), (CLIENT, "profiles"), (CLIENT, "gateways"),
                                           (INVITED, "subscription"), (INVITED, "settings")])
def test_a_section_the_role_has_not_is_an_error(role, section):
    with pytest.raises(ValueError):
        bar(role, section, gateways=True, at_root=False)


@pytest.mark.parametrize("whom", [admin(UID), who(UID, "user"), who(UID, "holder", state="invited")],
                         ids=["admin", "user", "holder"])
async def test_pressing_the_section_in_its_root_only_takes_the_spinner_off(sockdir, whom):
    async with entry(sockdir, whom) as s:
        s.tg.on("editMessageText", ok(True))
        dp = routers.make_dispatcher("server", link=s.link, port=s.port, db=s.db, gate=s.gate)
        await dp.feed_update(s.bot, s.presses(UID, HERE.pack()))
        assert [(m.__api_method__, m.text) for m in s.tg.sent] == [("answerCallbackQuery", None)]
