"""Выданный QR или файл не остаётся в чате, когда с него уходят любым путём (`bot/show.py`): ссылка `/start` на экран
(на месте живого меню и с меткой «-n»), устаревшая кнопка, выдача с другого сообщения — сообщение с ключом удаляется,
а не гаснет; ссылка-текст, которую экран правит на месте, и приглашение к вводу (гаснет) — как прежде.

Цена ошибки: погашенный QR остаётся в истории чата без «⬅️ В меню», а через 48 ч — навсегда.
"""
from __future__ import annotations

from typing import Any

import pytest
from aiogram import Dispatcher

from awgbot.bot import qr, routers, screens
from awgbot.bot.place import Place
from awgbot.bot.store import content, nav
from tests5.bot._agent import sockdir  # noqa: F401 — фикстура
from tests5.bot._entry import entry
from tests5.bot.devices._gen import UID, device, me, press, section, sent
from tests5.bot.devices.test_issue_once import FILE, LINK, PHONE, QR
from tests5.bot.test_home import mains  # noqa: F401 — фикстура
from tests5.kit.tg import bad

OTHER = 600                                          # другое сообщение с кнопкой выдачи (карточка, уведомление)


@pytest.fixture(autouse=True)
def _gif(monkeypatch) -> None:
    monkeypatch.setattr(qr, "vpn_link_to_qr_gif", lambda link: b"GIF89a-DUMMY")


@pytest.fixture
def online(monkeypatch) -> None:
    """Экран «📶 Онлайн» администратора — без чтений агента."""
    async def build(ref: int, **ctx: Any) -> screens.Parts:
        return "online", None
    monkeypatch.setitem(screens._BUILDERS, ("online", "admin"), build)


def _real(s) -> Dispatcher:
    return routers.make_dispatcher("server", link=s.link, port=s.port, db=s.db, gate=s.gate)


def _deleted(s) -> list[int]:
    return [m.message_id for m in sent(s, "deleteMessage")]


def _dimmed(s) -> list[int]:
    return [m.message_id for m in sent(s, "editMessageReplyMarkup")]


async def _gone(s, mid: int) -> None:
    assert mid in _deleted(s) and mid not in _dimmed(s)
    assert mid not in await s.db.run(content.pop, Place(UID))


@pytest.mark.parametrize("payload", ["online", "online-n"])
async def test_a_start_link_to_a_screen_deletes_the_issued_qr(sockdir, online, payload):
    async with entry(sockdir, me()) as s:
        dp, _ = await section(s, [device(PHONE)])
        await press(s, dp, f"d:gen_qr:{PHONE}")
        # текст у QR не правится: экран уходит новым сообщением
        s.tg.reset("editMessageText").on("editMessageText", bad("Bad Request: there is no text in the message to edit"))
        s.tg.sent.clear()
        await dp.feed_update(s.bot, s.says(UID, f"/start {payload}"))
        assert [m.text for m in sent(s, "sendMessage")] == ["online"]
        await _gone(s, QR)
        assert await s.db.run(nav.live, Place(UID)) == LINK


async def test_a_stale_button_deletes_the_issued_qr(sockdir, mains):
    async with entry(sockdir, me()) as s:
        await section(s, [device(PHONE)])
        dp = _real(s)
        await press(s, dp, f"d:gen_qr:{PHONE}")
        s.tg.sent.clear()
        await dp.feed_update(s.bot, s.presses(UID, "zz:old", mid=OTHER))
        assert [m.text for m in sent(s, "sendMessage")] == ["main admin"]
        await _gone(s, QR)


async def test_a_stale_button_dims_an_open_prompt_as_before(sockdir, mains):
    async with entry(sockdir, me()) as s:
        await section(s, [device(PHONE)])
        dp = _real(s)
        prompt = 700                                   # приглашение к вводу на месте живого меню (`show.ask_here`)
        await s.db.run(nav.set_live, Place(UID), prompt)
        await s.db.run(content.add, Place(UID), prompt)
        s.tg.sent.clear()
        await dp.feed_update(s.bot, s.presses(UID, "zz:old", mid=OTHER))
        assert [m.text for m in sent(s, "sendMessage")] == ["main admin"]
        assert prompt in _dimmed(s) and prompt not in _deleted(s)
        assert await s.db.run(content.pop, Place(UID)) == [prompt]


async def test_an_issue_from_another_message_deletes_the_earlier_qr(sockdir):
    async with entry(sockdir, me()) as s:
        dp, _ = await section(s, [device(PHONE)])
        await press(s, dp, f"d:gen_qr:{PHONE}")
        s.tg.sent.clear()
        await dp.feed_update(s.bot, s.presses(UID, f"d:gen_file:{PHONE}", mid=OTHER))
        assert len(sent(s, "sendDocument")) == 1
        await _gone(s, QR)
        assert await s.db.run(nav.live, Place(UID)) == FILE


async def test_a_start_link_edits_the_issued_link_in_place_as_before(sockdir, online):
    async with entry(sockdir, me()) as s:
        dp, _ = await section(s, [device(PHONE)])
        await press(s, dp, f"d:gen_link:{PHONE}")
        s.tg.sent.clear()
        await dp.feed_update(s.bot, s.says(UID, "/start online"))
        assert [m.message_id for m in sent(s, "editMessageText")] == [LINK]
        assert LINK not in _deleted(s) and sent(s, "sendMessage") == []
        assert await s.db.run(nav.live, Place(UID)) == LINK
