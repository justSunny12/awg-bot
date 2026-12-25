"""Отказ после ввода, экран которого уже закрыт: слой с причиной и «Закрыть» на списке устройств или на главной.

Цена ошибки: человек прислал имя устройства или сайты, пока место заняли или доступ сняли, — и видит обычный экран,
как будто всё получилось: строки итога у него нет.
"""
from __future__ import annotations

import pytest

from awgbot.agent.devices import api as devices_api
from awgbot.agent.routing import api as routing_api
from awgbot.bot import show
from awgbot.bot.callbacks import CancelCB, DeviceCB, GuideCB, RoutingCB
from awgbot.bot.handlers.client.devices import common
from awgbot.bot.keyboards.bar import steps
from awgbot.bot.middleware import CLIENT
from awgbot.render import chat as chat_words
from awgbot.render.devices import creation
from awgbot.render.rfaccess.terms import UNAVAILABLE
from awgbot.render.textfmt import rich
from awgbot.render.textfmt.atoms import fail
from tests5.bot.screens import test_rfaccess
from tests5.bot.screens.kit import world_admin as A
from tests5.bot.screens.kit.pair import pair
from tests5.bot.screens.kit.shots import Stand, stand
from tests5.bot.screens.kit.tape import Call
from tests5.bot.screens.kit.view import page_problems
from tests5.bot.screens.kit.world import PERSON
from tests5.bot.screens.kit.world_updates import Releases
from tests5.bot.screens.test_client_main import vasya

CID = 3                                        # профиль «Васи» в мире главной


NAMED = rich.head("👋 <b>Вася</b>")
LISTED = rich.path(*steps(CLIENT, "devices"), tail="2 из 2")


def _judged(s: Stand, why: str, caplog: pytest.LogCaptureFixture, *, host_is: str = NAMED, kind: str = "main") -> None:
    """Живое меню «Васи» — экран `kind`, который начинается с `host_is`, со слоем отказа `why`."""
    page = s.bot.tg.chats[PERSON][s.bot.live(PERSON)]["text"]
    host, _, layer = page.partition(rich.HR)
    assert host.startswith(host_is) and page_problems(Call("= edit #1", page), viewer=True) == []
    assert layer.startswith(rich.para(fail(why)))
    assert layer.endswith(rich.row(rich.button(chat_words.CLOSE, CancelCB(kind=kind, ref=0).pack())))
    assert show.LOST not in caplog.text


@pytest.mark.parametrize("ask, where", [
    (DeviceCB(action="add"), {"host_is": LISTED, "kind": common.LIST}), (GuideCB(guide="connect", step=-1), {"host_is": LISTED, "kind": common.LIST})],
    ids=["device-list", "guide"])
async def test_a_seat_taken_during_the_input_is_told_over_the_screen_it_leads_to(ask, where, tmp_path, monkeypatch, sockdir, caplog):
    async with stand(tmp_path, monkeypatch, sockdir) as s:
        await vasya(["Телефон"], limit=2)(s.world)
        await s.bot.say(PERSON, "/start")
        await s.bot.press(PERSON, ask.pack())
        await s.world.wire(s.world.admin, devices_api.Api, "devices", "add", CID, "Планшет")
        await s.bot.say(PERSON, "Ноутбук")
        _judged(s, creation.full(2, 2), caplog, **where)


async def test_an_access_taken_during_the_input_of_sites_is_told_on_the_main(tmp_path, monkeypatch, sockdir, caplog):
    async with pair(tmp_path, monkeypatch, sockdir, server_host=A.HOST, nets={"updates": Releases()}) as p:
        with p.sessions():
            await test_rfaccess.vasya()(p)
            s, me = p.server, test_rfaccess.IDS["me"]
            await s.bot.say(PERSON, "/start")
            await s.bot.press(PERSON, RoutingCB(action="panel", ref=me).pack())
            await s.bot.press(PERSON, RoutingCB(action="add", ref=me, tag="panel").pack())
            await s.world.wire(s.world.admin, routing_api.Api, "routing", "grants_put", [me], False)
            await s.bot.say(PERSON, "vk.com")
            _judged(s, UNAVAILABLE, caplog)
