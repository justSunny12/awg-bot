"""Выданный ключ не остаётся в чате и уходит на нажатие один раз (`bot/handlers/home.py`, `bot/dialog.py` через раздел
выдачи администратора): «⬅️ В меню» под QR или файлом удаляет это сообщение и присылает главную новым, а не удалилось
(старше 48 ч) — оно гаснет; под ссылкой главная, как прежде, правкой на месте. Второе нажатие выдачи того же
сообщения, пока первое ждёт агента или уже выдало, — устаревшая кнопка; отказ агента на первом оставляет кнопку
действующей — повтор выдаёт один раз.

Цена ошибки: QR или файл с ключом остаётся в истории чата навсегда; двойное касание присылает секрет дважды, и второе
сообщение с ключом переживает возврат в меню; после отказа агента кнопка выдачи мертва до нового меню.
"""
from __future__ import annotations

import asyncio
import threading
from typing import Any

import pytest
from aiogram.types import Update

from awgbot.agent.configs.model import Config
from awgbot.bot import qr
from awgbot.bot.place import Place
from awgbot.bot.store import content, nav
from awgbot.render import chat
from tests5.bot._agent import LIMIT_S, sockdir, until  # noqa: F401 — фикстура
from tests5.bot._entry import BOT_ID, WHEN, entry, person
from tests5.bot.devices._gen import CONF, UID, VPN, device, me, press, section, sent
from tests5.bot.test_home import mains  # noqa: F401 — фикстура
from tests5.kit.tg import bad

PHONE = 3
LINK, FILE, QR = 900, 901, 902                       # номера присланного: ответы подставного Telegram раздела
SECRETS = ("sendMessage", "sendDocument", "sendAnimation")
FILE_ID = {"file_id": "DUMMY", "file_unique_id": "DUMMY"}


@pytest.fixture(autouse=True)
def _gif(monkeypatch) -> None:
    monkeypatch.setattr(qr, "vpn_link_to_qr_gif", lambda link: b"GIF89a-DUMMY")


def _to_menu_under(s, mid: int, kind: str) -> Update:
    """«⬅️ В меню» под присланным QR (`animation`) или файлом (`document`): подпись вместо текста."""
    media = {**FILE_ID, "width": 1, "height": 1, "duration": 1} if kind == "animation" else FILE_ID
    msg = {"message_id": mid, "date": int(WHEN.timestamp()), "chat": {"id": UID, "type": "private"},
           "from": {"id": BOT_ID, "is_bot": True, "first_name": "Alpha"}, "caption": "c", kind: media,
           "reply_markup": {"inline_keyboard": [[{"text": "m", "callback_data": "m:main"}]]}}
    cb = {"id": f"q{mid}", "from": person(UID), "chat_instance": "ci", "data": "m:main", "message": msg}
    return Update.model_validate({"update_id": 1, "callback_query": cb}, context={"bot": s.bot})


def _said(s) -> list[str | None]:
    return [m.text for m in sent(s, "answerCallbackQuery")]


def _secrets(s) -> list[Any]:
    """Отправки с ключом: файл и QR — всегда, текст — только со ссылкой (главная и прочие тексты не в счёт)."""
    return [m for m in s.tg.sent if m.__api_method__ in SECRETS
            and (m.__api_method__ != "sendMessage" or VPN in str(m.text))]


@pytest.mark.parametrize(("button", "mid", "kind"), [(f"d:gen_qr:{PHONE}", QR, "animation"),
                                                     (f"d:gen_file:{PHONE}", FILE, "document")])
async def test_to_menu_under_the_qr_or_the_file_deletes_it_and_the_main_comes_anew(sockdir, mains, button, mid, kind):
    async with entry(sockdir, me()) as s:
        dp, _ = await section(s, [device(PHONE)])
        await press(s, dp, button)
        s.tg.sent.clear()
        await dp.feed_update(s.bot, _to_menu_under(s, mid, kind))
        assert s.tg.names() == ["answerCallbackQuery", "deleteMessage", "sendMessage"]
        assert sent(s, "deleteMessage")[0].message_id == mid
        assert sent(s, "sendMessage")[0].text == "main admin"
        assert await s.db.run(nav.live, Place(UID)) == LINK and await s.db.run(content.pop, Place(UID)) == []


async def test_an_undeletable_qr_goes_dim_and_the_main_comes_anew(sockdir, mains):
    async with entry(sockdir, me()) as s:
        dp, _ = await section(s, [device(PHONE)])
        await press(s, dp, f"d:gen_qr:{PHONE}")
        s.tg.reset("deleteMessage").on("deleteMessage", bad("Bad Request: message can't be deleted"))
        s.tg.sent.clear()
        await dp.feed_update(s.bot, _to_menu_under(s, QR, "animation"))
        assert s.tg.names() == ["answerCallbackQuery", "deleteMessage", "editMessageReplyMarkup", "sendMessage"]
        dim = sent(s, "editMessageReplyMarkup")[0]
        assert dim.message_id == QR and dim.reply_markup is None
        assert await s.db.run(nav.live, Place(UID)) == LINK


async def test_to_menu_under_the_link_edits_it_into_the_main_as_before(sockdir, mains):
    async with entry(sockdir, me()) as s:
        dp, _ = await section(s, [device(PHONE)])
        await press(s, dp, f"d:gen_link:{PHONE}")
        s.tg.sent.clear()
        await dp.feed_update(s.bot, s.presses(UID, "m:main", mid=LINK))
        assert s.tg.names() == ["answerCallbackQuery", "editMessageText"]
        edited = sent(s, "editMessageText")[0]
        assert edited.message_id == LINK and edited.text == "main admin"


@pytest.mark.parametrize("button", [f"d:gen_link:{PHONE}", f"d:gen_qr:{PHONE}", f"d:gen_file:{PHONE}"])
async def test_a_double_tap_issues_once_and_the_second_tap_is_stale(sockdir, button):
    async with entry(sockdir, me()) as s:
        dp, fakes = await section(s, [device(PHONE)])
        entered, go = threading.Event(), threading.Event()

        def held(device: int) -> Config:
            entered.set()
            go.wait(LIMIT_S)
            return Config(device=device, conf=CONF, vpn=VPN)  # type: ignore[arg-type]
        fakes.configs.reset("of_device").answer_with("of_device", held)
        first = asyncio.ensure_future(press(s, dp, button))
        try:
            await until(entered.is_set)
            await press(s, dp, button)
            assert _said(s) == [chat.STALE_MENU]
        finally:
            go.set()
            await first
        await press(s, dp, button)                     # и после выдачи — то же
        assert _said(s).count(chat.STALE_MENU) == 2
        assert len(fakes.configs.calls_of("of_device")) == 1 and len(_secrets(s)) == 1


async def test_a_refusal_on_the_first_tap_leaves_the_button_and_the_repeat_issues_once(sockdir):
    async with entry(sockdir, me()) as s:
        dp, fakes = await section(s, [device(PHONE)])
        fakes.configs.reset("of_device").refuse("of_device", "unavailable", {}) \
            .answer_with("of_device", lambda device: Config(device=device, conf=CONF, vpn=VPN))  # type: ignore[arg-type]
        await press(s, dp, f"d:gen_link:{PHONE}")
        assert _secrets(s) == []
        await press(s, dp, f"d:gen_link:{PHONE}")
        assert chat.STALE_MENU not in _said(s)
        assert len(fakes.configs.calls_of("of_device")) == 2 and len(_secrets(s)) == 1
