"""Помощники показа (`bot/show.py`) — ровно одно меню с кнопками и там, где Telegram отказал: живое меню, которое
не удалить (старше 48 ч: пачка удаления пропускает его молча), при /start и уборке служебных гаснет; правка, которую
Telegram отверг (подпись к фото не правится текстом), — экран новым сообщением, прежнее гаснет и теряет итог.
Итог в запись ложится только у живого меню; «без изменений» записи не заводит и момента отправки не трогает.

Цена ошибки: два сообщения с кнопками — старые кнопки ведут в прошлое состояние; итог на чужом сообщении потом
превращает его в след; запись с моментом отправки по часам хоста снимает «Скрыть» не в срок.
"""
from __future__ import annotations

import pytest

from awgbot.bot import show
from awgbot.bot.place import Place
from awgbot.bot.store import msgs, nav
from tests5.bot._chat import WHEN
from tests5.bot.test_show import CH, _no_screens, chat, clock, db, live_menu, menu, note_of, one_live  # noqa: F401

def menus(tg) -> list[int]:
    """Сообщения с кнопками действия — меню (след с одной «Скрыть» меню не считается)."""
    return [m for m in tg.alive(CH) if tg.chats[CH][m]["kb"].inline_keyboard[0][0].callback_data != "hd"]


@pytest.mark.parametrize("batch", ["accepted", "refused"])
async def test_start_with_an_undeletable_live_menu_leaves_exactly_one_menu(chat, db, batch):
    bot, tg = chat
    ids = [await live_menu(bot, tg, db, label=str(i)) for i in range(3)]
    tg.stuck.add((CH, ids[-1]))                                   # старше 48 ч: пачка пропустит его молча
    if batch == "refused":
        tg.fail["deleteMessages"] = [RuntimeError("DUMMY")]
    await show.purge_menus(bot, db, Place(CH))
    assert tg.has(CH, ids[-1]) and tg.chats[CH][ids[-1]]["kb"] is None and nav.live(db, Place(CH)) is None
    await show.send_menu(tg.says(CH), db, "m", menu("m"))
    one_live(tg, db)


@pytest.mark.parametrize("batch", ["accepted", "refused"])
async def test_cleanup_with_an_undeletable_live_finisher_leaves_exactly_one_menu(chat, db, batch):
    bot, tg = chat
    await live_menu(bot, tg, db)
    await show.ask_tracked(tg.says(CH), db, "q")
    await show.content_finisher(tg.says(CH), db, "done", "admin")
    fin = nav.live(db, Place(CH))
    tg.stuck.add((CH, fin))
    if batch == "refused":
        tg.fail["deleteMessages"] = [RuntimeError("DUMMY")]
    await show.cleanup_content(bot, db, Place(CH))
    assert tg.has(CH, fin) and tg.chats[CH][fin]["kb"] is None and nav.live(db, Place(CH)) is None
    await show.send_menu(tg.says(CH), db, "m", menu("m"))
    one_live(tg, db)


async def test_delete_many_names_what_was_not_deleted_one_by_one_only(chat):
    bot, tg = chat
    ids = [tg.post(CH) for _ in range(3)]
    tg.stuck.add((CH, ids[0]))
    assert await show.delete_many(bot, CH, ids) == []              # принятая пачка — удалена целиком
    more = [tg.post(CH) for _ in range(2)]
    tg.fail["deleteMessages"] = [RuntimeError("DUMMY")]
    assert await show.delete_many(bot, CH, [ids[0], *more]) == [ids[0]]
    assert not any(tg.has(CH, m) for m in more)


async def test_a_refused_edit_of_a_photo_menu_leaves_exactly_one_menu_and_no_old_note(chat, db, clock):
    bot, tg = chat
    old = (await bot.send_photo(CH, "DUMMY", caption="✅ a\n\ncard", reply_markup=menu("a"))).message_id
    await db.run(nav.touch, Place(CH), old)
    await db.run(msgs.put, CH, old, "2026-11-01T00:00:00+00:00", "x", None, [], "✅ a", True, now=WHEN)
    await show.edit(tg.press(CH, old), db, "next", menu("b"), note="✅ b")
    new = nav.live(db, Place(CH))
    assert new != old and menus(tg) == [new] and note_of(db, old) == "" and note_of(db, new) == "✅ b"


async def test_a_note_on_a_message_that_is_not_the_live_menu_is_not_recorded(chat, db, clock):
    bot, tg = chat
    live = await live_menu(bot, tg, db)
    other = tg.post(CH, "old", menu("o"))
    await show.edit(tg.press(CH, other), db, "x", menu("x"), note="✅ x")
    assert tg.chats[CH][other]["text"] == "✅ x\n\nx" and note_of(db, other) == "" and nav.live(db, Place(CH)) == live


async def test_not_modified_without_a_record_starts_none(chat, db, clock):
    bot, tg = chat
    mid = tg.post(CH, "✅ ok\n\nm", menu())
    await db.run(nav.set_live, Place(CH), mid)
    await show.edit(tg.press(CH, mid), db, "m", menu(), note="✅ ok")
    assert msgs.get(db, CH, mid) is None


async def test_not_modified_with_a_record_keeps_its_sent_moment(chat, db, clock):
    bot, tg = chat
    mid = tg.post(CH, "✅ ok\n\nm", menu())
    await db.run(nav.set_live, Place(CH), mid)
    await db.run(msgs.put, CH, mid, "2026-10-01T00:00:00+00:00", "x", None, [], "✅ old", now=WHEN)
    before = msgs.get(db, CH, mid)
    await show.edit(tg.press(CH, mid), db, "m", menu(), note="✅ ok")
    after = msgs.get(db, CH, mid)
    assert before is not None and after is not None and after.sent == before.sent and after.note == "✅ ok"
