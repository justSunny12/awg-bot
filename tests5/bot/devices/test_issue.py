"""Выдача конфига устройства (`bot/issue.py` через раздел администратора) над подставным агентом: в чат уходит ровно
то, что отдал агент, — ссылка `Config.vpn`, документ `Config.conf`, QR из `Config.vpn`; конфиг читается одиночным
вызовом до того, как нажатое уходит; любой отказ выдачи — всплывашка, ничего не удалено и не прислано; содержимое —
служебное, сообщение с выходом — живое меню.

Цена ошибки: человек получает чужой или испорченный конфиг, секрет остаётся в чате после возврата в меню, меню
пропадает при отказе агента и человек остаётся без кнопок.
"""
from __future__ import annotations

import re

import pytest

from awgbot.bot import qr
from awgbot.bot.handlers.admin.devices import gen
from awgbot.bot.store import content, nav
from awgbot.render import issue as words
from awgbot.render.textfmt.atoms import toast_cap
from tests5.bot._agent import sockdir  # noqa: F401 — фикстура
from tests5.bot._entry import entry
from tests5.bot.devices._gen import CONF, UID, VPN, device, me, press, section, sent

PHONE = 3


async def test_the_link_is_exactly_the_vpn_of_the_config_and_its_message_becomes_the_live_menu(sockdir):
    async with entry(sockdir, me()) as s:
        dp, fakes = await section(s, [device(PHONE)])
        await press(s, dp, f"d:gen_link:{PHONE}")
        assert s.tg.names() == ["deleteMessage", "sendMessage", "answerCallbackQuery"]
        text = sent(s, "sendMessage")[0].text
        assert re.findall(r"<code>(.*?)</code>", text) == [VPN] and text.endswith(words.finish_link("Phone"))
        assert len(fakes.configs.calls_of("of_device")) == 1
        assert await s.db.run(nav.live, UID) == 900
        assert await s.db.run(content.pop, UID) == [900]       # секрет уходит уборкой при возврате в меню


async def test_the_file_is_exactly_the_conf_of_the_config(sockdir):
    async with entry(sockdir, me()) as s:
        dp, _ = await section(s, [device(PHONE, "Phone of Ann")])
        await press(s, dp, f"d:gen_file:{PHONE}")
        assert s.tg.names() == ["deleteMessage", "sendDocument", "answerCallbackQuery"]
        doc = sent(s, "sendDocument")[0]
        assert doc.document.data == CONF.encode("utf-8") and doc.document.filename == "Phone_of_Ann.conf"
        assert doc.caption == words.finish_file("Phone of Ann")
        assert await s.db.run(nav.live, UID) == 901 and await s.db.run(content.pop, UID) == [901]


async def test_the_qr_is_drawn_from_the_vpn_of_the_config(sockdir, monkeypatch):
    drawn: list[str] = []

    def draw(link: str) -> bytes:
        drawn.append(link)
        return b"GIF89a-DUMMY"
    monkeypatch.setattr(qr, "vpn_link_to_qr_gif", draw)
    async with entry(sockdir, me()) as s:
        dp, _ = await section(s, [device(PHONE)])
        await press(s, dp, f"d:gen_qr:{PHONE}")
        assert drawn == [VPN]
        assert s.tg.names() == ["deleteMessage", "sendAnimation", "answerCallbackQuery"]
        assert sent(s, "sendAnimation")[0].animation.data == b"GIF89a-DUMMY"
        assert await s.db.run(nav.live, UID) == 902


async def test_the_config_is_read_alone_and_not_in_a_batch(sockdir):
    async with entry(sockdir, me()) as s:
        dp, _ = await section(s, [device(PHONE)])
        await press(s, dp, "m:gen_link")
        assert [n for n in s.agent.batches if n > 1] == []
        assert ("configs.of_device", f"telegram:{UID}") in s.agent.actors


@pytest.mark.parametrize(("name", "data"), [("failed", {"why": "no_device"}), ("failed", {"why": "gateway"}),
                                            ("failed", {"why": "no_key"}), ("unavailable", {})])
async def test_any_refusal_of_the_config_is_a_toast_and_the_menu_stays(sockdir, name, data):
    async with entry(sockdir, me()) as s:
        dp, _ = await section(s, [device(PHONE)], refuse=(name, data))
        await press(s, dp, f"d:gen_link:{PHONE}")
        assert s.tg.names() == ["answerCallbackQuery"]
        answer = sent(s, "answerCallbackQuery")[0]
        assert answer.show_alert is True
        if name == "failed":
            assert answer.text == toast_cap(gen.REFUSED[data["why"]])
        assert await s.db.run(content.pop, UID) == []


async def test_a_device_without_a_key_is_the_dialog_in_place_and_the_config_is_not_asked(sockdir):
    async with entry(sockdir, me()) as s:
        dp, fakes = await section(s, [device(PHONE, keyed=False)])
        await press(s, dp, f"d:gen_qr:{PHONE}")
        assert s.tg.names() == ["editMessageText", "answerCallbackQuery"]
        edit = sent(s, "editMessageText")[0]
        assert edit.text == words.unmanaged("Phone")
        assert [b.callback_data for row in edit.reply_markup.inline_keyboard for b in row] == [f"dd:{PHONE}:ask", "m:main"]
        assert fakes.configs.calls_of("of_device") == []
