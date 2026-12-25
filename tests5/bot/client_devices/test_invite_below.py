"""Приглашение с кодом под живым меню (`show.below`): прежние служебные чата уходят после отправки нового — не до; живое
меню остаётся; код — на учёте выданного (уходит ночью), пояснение — служебное без отметки выдачи; отправка сорвалась —
прежнее приглашение цело и на учёте.

Цена ошибки: прежнее приглашение удалено, а новое не пришло; код остаётся в чате навсегда или пояснение уходит ночью как
секрет; живое меню пропадает из-под приглашения.
"""
from __future__ import annotations

import pytest
from aiogram.exceptions import TelegramBadRequest

from awgbot.bot import show
from awgbot.bot.place import Place
from awgbot.bot.store import content, nav
from tests5.bot._agent import sockdir  # noqa: F401 — фикстура
from tests5.bot._entry import entry
from tests5.bot.client_devices._stand import MID, UID, calls
from tests5.bot.devices._gen import message
from tests5.kit.tg import bad, ok

FOREVER = 2 ** 40                       # момент «позже любой выдачи»: всё выданное


async def _ready(s) -> Place:
    """Чат с живым меню `MID` (оно и само на учёте служебных: было приглашением к вводу), прежним приглашением 600
    (выданное) и его пояснением 601 (служебное)."""
    place = Place(UID)
    nav.touch(s.db, place, MID)
    content.add(s.db, place, MID)
    content.add(s.db, place, 600, issued=1)
    content.add(s.db, place, 601)
    return place


async def test_below_sends_first_then_takes_the_previous_out_and_marks_only_the_code_as_issued(sockdir):
    async with entry(sockdir) as s:
        place = await _ready(s)
        s.tg.reset("sendMessage").on("sendMessage", ok(message(701)), ok(message(702)))
        s.tg.sent.clear()
        await show.below(s.bot, s.db, place, ("code DUMMY", None), ("note", None))
        names = [m.__api_method__ for m in s.tg.sent]
        assert names[:2] == ["sendMessage", "sendMessage"], "прежнее ушло до отправки нового"
        gone = [i for m in calls(s, "deleteMessages") for i in m.message_ids] + [
            m.message_id for m in calls(s, "deleteMessage")]
        assert set(gone) == {600, 601} and MID not in gone
        assert nav.live(s.db, place) == MID, "живое меню не осталось"
        assert content.issued(s.db, FOREVER) == [(UID, 701)], "на учёте выданного — не один код"
        assert content.pop(s.db, place) == [701, 702], "пояснение не служебное"


async def test_a_failed_send_keeps_the_previous_invite_in_the_chat_and_on_record(sockdir):
    async with entry(sockdir) as s:
        place = await _ready(s)
        s.tg.reset("sendMessage").on("sendMessage", bad("Bad Request: chat not found"))
        s.tg.sent.clear()
        with pytest.raises(TelegramBadRequest):
            await show.below(s.bot, s.db, place, ("code DUMMY", None), ("note", None))
        assert calls(s, "deleteMessages") == [] and calls(s, "deleteMessage") == []
        assert content.issued(s.db, FOREVER) == [(UID, 600)] and nav.live(s.db, place) == MID
