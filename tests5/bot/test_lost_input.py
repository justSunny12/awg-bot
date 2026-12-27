"""Текст в приглашение, чей диалог пропал с перезапуском бота: секрет уходит из чата, ввод назван закрытым.

Цена ошибки: администратор присылает ключевую фразу копий в висящее приглашение — её никто не берёт и не убирает: фраза
остаётся в истории чата рядом с файлами, которые она открывает; чужой текст без приглашения стал бы исчезать из чата.
"""
from __future__ import annotations

from awgbot.bot.place import Place
from awgbot.bot.store import content, nav
from awgbot.render import chat
from tests5.bot._agent import sockdir  # noqa: F401 — фикстура
from tests5.bot.gateways._stand import stand
from tests5.bot.settings._stand import UID


def _deleted(h, mid: int) -> bool:
    return any(m.__api_method__ == "deleteMessage" and m.message_id == mid for m in h.s.tg.sent)


async def _says(h, text: str) -> int:
    upd = h.s.says(UID, text)
    await h.dp.feed_update(h.s.bot, upd)
    return int(upd.message.message_id)


async def test_a_text_for_a_prompt_without_its_dialog_leaves_the_chat_and_is_answered(sockdir):  # noqa: F811
    async with stand(sockdir) as h:
        nav.set_live(h.s.db, Place(UID), 4100)
        content.add(h.s.db, Place(UID), 4100)
        mid = await _says(h, "DUMMY phrase of the copies")
        assert _deleted(h, mid), "секрет остался в истории чата"
        assert chat.INPUT_LOST in h.shown
        again = await _says(h, "ещё слово")
        assert not _deleted(h, again), "приглашения больше нет — чужой текст не трогается"


async def test_a_text_without_a_prompt_is_not_touched(sockdir):  # noqa: F811
    async with stand(sockdir) as h:
        nav.set_live(h.s.db, Place(UID), 4100)
        sent = len(h.s.tg.sent)
        mid = await _says(h, "привет")
        assert not _deleted(h, mid) and len(h.s.tg.sent) == sent
