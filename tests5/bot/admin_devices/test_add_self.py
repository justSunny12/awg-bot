"""«➕ Устройство» администратора себе — над собранной ролью сервера: имя вводится слоем над экраном, откуда начали
(главная или «📱 Мои устройства»), туда же ведёт «Отмена»; негодное имя — тот же слой с причиной, ввод жив; мест нет —
всплывашка со счётом, экран на месте и ввод не открыт; место заняли, пока вводилось имя, — список с причиной слоем, ввод
закрыт; агент занят — ввод жив.

Цена ошибки: «Отмена» уводит с экрана, на котором человек был; опечатка в имени закрывает ввод; имя, присланное после
отказа, заводит устройство, о котором уже сказано «не создано».
"""
from __future__ import annotations

import pytest

from awgbot.agent.users import api as users_api
from awgbot.bot.callbacks import AdminSelfCB, CancelCB, Menu
from awgbot.bot.handlers.admin.devices import common
from awgbot.bot.inputs import DEVICE_NAME_MAX
from awgbot.bot.keyboards.devices import mine
from awgbot.bot.keyboards.devices.terms import FROM_LIST, FROM_MAIN
from awgbot.bot.keyboards.profiles.terms import MAIN
from awgbot.proto.errors import ApiError
from awgbot.render import chat as chat_words
from awgbot.render.devices import creation
from awgbot.render.devices import mine as mine_words
from awgbot.render.devices import new as words
from awgbot.render.devices import terms
from awgbot.render.panel.admin import MY_DEVICES
from awgbot.render.textfmt import rich
from awgbot.render.textfmt.atoms import fail
from tests5.bot.admin_devices._stand import ADMIN, admin_on, bodies, dialog_of, press, say, seats, spy, toasts
from tests5.bot.screens.kit import world_admin as A

STARTS = {"main": ((), FROM_MAIN, MAIN), "list": ((Menu(action=mine.SCREEN),), FROM_LIST, common.MINE)}
HERE = f"<b>{mine_words.NAME}</b>"          # путь списка: главная своим устройствам говорит без пути


def _asked(back: str, why: str = "") -> str:
    """Слой имени: причина отказа, вопрос и «Отмена» туда, откуда начали."""
    return "".join([rich.para(fail(why)) if why else "", *words.name(2, 0, friend=False),
                    rich.row(rich.button(chat_words.CANCEL, CancelCB(kind=back).pack()))])


@pytest.mark.parametrize("case", STARTS)
async def test_the_name_is_asked_over_the_screen_it_was_started_from(case, tmp_path, monkeypatch, sockdir):
    ready, action, back = STARTS[case]
    async with admin_on(tmp_path, monkeypatch, sockdir) as s:
        for step in ready:
            await press(s, step)
        await press(s, AdminSelfCB(action=action))
        host, layer, inside = rich.split(bodies(s)[-1])
        assert terms.ADD not in host, "над вопросом — вторая такая же кнопка"
        assert layer == _asked(back) and (HERE in host) is (case == "list")
        assert inside == ("" if case == "list" else MY_DEVICES), "вопрос — не там, где нажали"
        for said, why in (("   ", chat_words.NAME_EMPTY), ("я" * (DEVICE_NAME_MAX + 1), chat_words.name_long(DEVICE_NAME_MAX))):
            await say(s, said)
            host, layer, again = rich.split(bodies(s)[-1])
            assert layer == _asked(back, why) and terms.ADD not in host and again == inside, "повтор ввода переехал"
        await press(s, CancelCB(kind=back))
        assert rich.HR not in bodies(s)[-1] and terms.ADD in bodies(s)[-1] and (HERE in bodies(s)[-1]) is (case == "list")
        seen = spy(monkeypatch)
        await say(s, "iPad")
        assert "devices.add" not in seen, "ввод закрыт отменой"


async def _limit(s, n: int) -> None:
    await s.world.wire(ADMIN, users_api.Api, "users", "limit_put", A.ADM, n, False)


async def test_no_seat_is_an_alert_with_the_count_and_no_input(tmp_path, monkeypatch, sockdir):
    async with admin_on(tmp_path, monkeypatch, sockdir) as s:
        await _limit(s, 1)
        s.bot.tg.calls.clear()
        await press(s, AdminSelfCB(action=FROM_MAIN))
        assert toasts(s) == [creation.full(2, 1)] and bodies(s) == []
        assert "ctx_kind" not in await dialog_of(s)


async def test_a_seat_taken_meanwhile_is_said_over_the_list_and_closes_the_input(tmp_path, monkeypatch, sockdir):
    async with admin_on(tmp_path, monkeypatch, sockdir) as s:
        await press(s, AdminSelfCB(action=FROM_MAIN))
        await _limit(s, 2)
        await say(s, "iPad")
        host, layer, _ = rich.split(bodies(s)[-1])
        assert HERE in host and layer.startswith(rich.para(fail(creation.full(2, 2)))), bodies(s)[-1]
        await _limit(s, 0)
        await say(s, "iPad")
        assert (await seats(s, A.ADM)).used == 2


async def test_a_busy_agent_keeps_the_input(tmp_path, monkeypatch, sockdir):
    async with admin_on(tmp_path, monkeypatch, sockdir) as s:
        await press(s, AdminSelfCB(action=FROM_MAIN))
        spy(monkeypatch, {"devices.add": [ApiError("busy", {})]})
        await say(s, "iPad")
        assert (await seats(s, A.ADM)).used == 2
        await say(s, "iPad")
        assert (await seats(s, A.ADM)).used == 3
