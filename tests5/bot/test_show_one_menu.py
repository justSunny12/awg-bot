"""Помощники показа (`bot/show.py`) — ровно одно меню с кнопками и там, где Telegram отказал: живое меню, которое
не удалить (старше 48 ч: пачка удаления пропускает его молча), при /start и уборке служебных гаснет; правка, которую
Telegram отверг (подпись к фото не правится текстом), — экран новым сообщением, прежнее уходит.

Цена ошибки: два сообщения с кнопками — старые кнопки ведут в прошлое состояние.
"""
from __future__ import annotations

import pytest

from awgbot.bot import show, tidy
from awgbot.bot.place import Place
from awgbot.bot.store import nav
from tests5.bot._chat import finish
from tests5.bot.test_show import CH, _no_screens, chat, db, live_menu, menu, one_live  # noqa: F401


@pytest.mark.parametrize("batch", ["accepted", "refused"])
async def test_start_with_an_undeletable_live_menu_leaves_exactly_one_menu(chat, db, batch):
    bot, tg = chat
    ids = [await live_menu(bot, tg, db, label=str(i)) for i in range(3)]
    tg.stuck.add((CH, ids[-1]))                                   # старше 48 ч: пачка пропустит его молча
    if batch == "refused":
        tg.fail["deleteMessages"] = [RuntimeError("DUMMY")]
    await tidy.purge_menus(bot, db, Place(CH))
    assert tg.has(CH, ids[-1]) and tg.chats[CH][ids[-1]]["kb"] is None and nav.live(db, Place(CH)) is None
    await show.send_menu(tg.says(CH), db, "m", menu("m"))
    one_live(tg, db)


@pytest.mark.parametrize("batch", ["accepted", "refused"])
async def test_cleanup_with_an_undeletable_live_finisher_leaves_exactly_one_menu(chat, db, batch):
    bot, tg = chat
    await live_menu(bot, tg, db)
    await show.ask_tracked(tg.says(CH), db, "q")
    await finish(tg, db, CH, "done", menu("fin"))
    fin = nav.live(db, Place(CH))
    tg.stuck.add((CH, fin))
    if batch == "refused":
        tg.fail["deleteMessages"] = [RuntimeError("DUMMY")]
    await tidy.cleanup_content(bot, db, Place(CH))
    assert tg.has(CH, fin) and tg.chats[CH][fin]["kb"] is None and nav.live(db, Place(CH)) is None
    await show.send_menu(tg.says(CH), db, "m", menu("m"))
    one_live(tg, db)


async def test_delete_many_names_what_was_not_deleted_one_by_one_only(chat):
    bot, tg = chat
    ids = [tg.post(CH) for _ in range(3)]
    tg.stuck.add((CH, ids[0]))
    assert await tidy.delete_many(bot, CH, ids) == []              # принятая пачка — удалена целиком
    more = [tg.post(CH) for _ in range(2)]
    tg.fail["deleteMessages"] = [RuntimeError("DUMMY")]
    assert await tidy.delete_many(bot, CH, [ids[0], *more]) == [ids[0]]
    assert not any(tg.has(CH, m) for m in more)


async def test_a_refused_edit_of_a_photo_menu_leaves_exactly_one_menu(chat, db):
    bot, tg = chat
    old = (await bot.send_photo(CH, "DUMMY", caption="✅ a\n\ncard", reply_markup=menu("a"))).message_id
    await db.run(nav.touch, Place(CH), old)
    await show.edit(tg.press(CH, old), db, "next", menu("b"), note="✅ b")
    new = nav.live(db, Place(CH))
    assert new != old and tg.alive(CH) == [new] and not tg.has(CH, old) and tg.chats[CH][new]["text"] == "✅ b\n\nnext"
