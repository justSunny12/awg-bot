"""Ключ по одному нажатию уходит один раз на любом пути (`bot/dialog.py`, раздел выдачи администратора): нажатое
берётся до чтений агента, и «⬅️ В меню» между двумя нажатиями взятия не стирает; второе нажатие получает только
всплывашку — выданное остаётся живым меню с выходом, новой главной нет; срыв после того, как нажатое пошло под
удаление, взятия не снимает; нажатого в чате уже нет — выдачи нет.

Цена ошибки: второе сообщение с ключом в чате; только что выданный QR гаснет под новой главной и остаётся в истории
без «⬅️ В меню».
"""
from __future__ import annotations

import asyncio
import threading

import pytest
from aiogram import Dispatcher

from awgbot.agent.configs.model import Config
from awgbot.bot import qr, routers
from awgbot.bot.place import Place
from awgbot.bot.store import nav
from awgbot.proto.types import Page
from awgbot.render import chat
from tests5.bot._agent import LIMIT_S, sockdir, until  # noqa: F401 — фикстура
from tests5.bot._entry import entry
from tests5.bot.devices._gen import CONF, MID, UID, VPN, device, me, press, section, sent
from tests5.bot.devices.test_issue_once import PHONE, QR, _said, _secrets, _to_menu_under
from tests5.bot.test_home import mains  # noqa: F401 — фикстура
from tests5.kit.tg import bad


@pytest.fixture(autouse=True)
def _gif(monkeypatch) -> None:
    monkeypatch.setattr(qr, "vpn_link_to_qr_gif", lambda link: b"GIF89a-DUMMY")


def _real(s) -> Dispatcher:
    """Диспетчер с настоящей главной у устаревшей кнопки — её сообщения и гашения видны в записи Telegram."""
    return routers.make_dispatcher("server", link=s.link, port=s.port, db=s.db, gate=s.gate)


@pytest.mark.parametrize(("button", "read"), [("m:gen_qr", "list"), (f"d:gen_qr:{PHONE}", "get")])
async def test_to_menu_between_two_taps_does_not_free_the_second(sockdir, mains, button, read):
    async with entry(sockdir, me()) as s:
        dp, fakes = await section(s, [device(PHONE)])
        await press(s, dp, button)
        entered, go = threading.Event(), threading.Event()

        def held(*args: object, **kw: object) -> object:
            entered.set()
            go.wait(LIMIT_S)
            return Page(items=(device(PHONE),), next=None) if read == "list" else device(PHONE)
        fakes.devices.reset(read).answer_with(read, held)
        second = asyncio.ensure_future(press(s, dp, button))
        try:
            await until(lambda: entered.is_set() or second.done())
            await dp.feed_update(s.bot, _to_menu_under(s, QR, "animation"))
        finally:
            go.set()
            await second
        assert len(fakes.configs.calls_of("of_device")) == 1 and len(_secrets(s)) == 1
        assert chat.STALE_MENU in _said(s)


async def test_a_late_second_tap_leaves_the_issued_qr_live_and_sends_no_main(sockdir, mains):
    async with entry(sockdir, me()) as s:
        await section(s, [device(PHONE)])
        dp = _real(s)
        await press(s, dp, f"d:gen_qr:{PHONE}")
        s.tg.sent.clear()
        await press(s, dp, f"d:gen_qr:{PHONE}")
        assert s.tg.names() == ["answerCallbackQuery"] and _said(s) == [chat.STALE_MENU]
        assert await s.db.run(nav.live, Place(UID)) == QR


async def test_a_tap_during_the_issue_sends_no_extra_main(sockdir, mains):
    async with entry(sockdir, me()) as s:
        _, fakes = await section(s, [device(PHONE)])
        dp = _real(s)
        entered, go = threading.Event(), threading.Event()

        def held(device: int) -> Config:
            entered.set()
            go.wait(LIMIT_S)
            return Config(device=device, conf=CONF, vpn=VPN)  # type: ignore[arg-type]
        fakes.configs.reset("of_device").answer_with("of_device", held)
        first = asyncio.ensure_future(press(s, dp, f"d:gen_qr:{PHONE}"))
        try:
            await until(entered.is_set)
            await press(s, dp, f"d:gen_qr:{PHONE}")
        finally:
            go.set()
            await first
        assert _said(s).count(chat.STALE_MENU) == 1 and sent(s, "sendMessage") == []
        assert sent(s, "editMessageReplyMarkup") == [] and len(_secrets(s)) == 1
        assert await s.db.run(nav.live, Place(UID)) == QR


async def test_a_failure_after_the_pressed_message_went_keeps_it_taken(sockdir):
    async with entry(sockdir, me()) as s:
        dp, fakes = await section(s, [device(PHONE)])
        s.tg.reset("sendAnimation").on("sendAnimation", bad("Bad Request: wrong file identifier"))
        await press(s, dp, f"d:gen_qr:{PHONE}")
        assert sent(s, "deleteMessage")[0].message_id == MID
        await press(s, dp, f"d:gen_qr:{PHONE}")
        assert len(fakes.configs.calls_of("of_device")) == 1 and len(sent(s, "sendAnimation")) == 1
        assert _said(s)[-1] == chat.STALE_MENU


async def test_a_tap_on_a_message_telegram_no_longer_has_issues_nothing(sockdir):
    async with entry(sockdir, me()) as s:
        dp, _ = await section(s, [device(PHONE)])
        s.tg.reset("deleteMessage").on("deleteMessage", bad("Bad Request: message to delete not found"))
        await press(s, dp, f"d:gen_qr:{PHONE}")
        assert _secrets(s) == [] and _said(s) == [chat.STALE_MENU] and sent(s, "editMessageReplyMarkup") == []


async def test_an_undeletable_pressed_message_goes_dim_and_the_key_is_issued(sockdir):
    async with entry(sockdir, me()) as s:
        dp, _ = await section(s, [device(PHONE)])
        s.tg.reset("deleteMessage").on("deleteMessage", bad("Bad Request: message can't be deleted"))
        await press(s, dp, f"d:gen_qr:{PHONE}")
        assert [m.message_id for m in sent(s, "editMessageReplyMarkup")] == [MID] and len(_secrets(s)) == 1

