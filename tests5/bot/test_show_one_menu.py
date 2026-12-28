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
from awgbot.render import bar
from tests5.bot._chat import finish, service
from tests5.bot.test_show import CH, _no_screens, chat, db, live_menu, menu, one_live  # noqa: F401


@pytest.mark.parametrize("batch", ["accepted", "refused"])
async def test_start_with_an_undeletable_live_menu_leaves_exactly_one_menu(chat, db, batch):
    bot, tg = chat
    ids = [await live_menu(bot, tg, db, label=str(i)) for i in range(3)]
    tg.stuck.add((CH, ids[-1]))                                   # старше 48 ч: пачка пропустит его молча
    if batch == "refused":
        tg.fail["deleteMessages"] = [RuntimeError("DUMMY")]
    await tidy.start_over(bot, db, Place(CH))
    assert tg.has(CH, ids[-1]) and tg.chats[CH][ids[-1]]["kb"] is None and nav.live(db, Place(CH)) is None
    await show.send_menu(tg.says(CH), db, "m", menu("m"))
    one_live(tg, db)


@pytest.mark.parametrize("batch", ["accepted", "refused"])
async def test_cleanup_with_an_undeletable_live_finisher_leaves_exactly_one_menu(chat, db, batch):
    bot, tg = chat
    await live_menu(bot, tg, db)
    await service(tg, db, CH)
    await finish(tg, db, CH, "done", menu("fin"))
    fin = nav.live(db, Place(CH))
    tg.stuck.add((CH, fin))
    if batch == "refused":
        tg.fail["deleteMessages"] = [RuntimeError("DUMMY")]
    await tidy.cleanup_content(bot, db, Place(CH))
    assert tg.has(CH, fin) and tg.chats[CH][fin]["kb"] is None and nav.live(db, Place(CH)) is None
    await show.send_menu(tg.says(CH), db, "m", menu("m"))
    one_live(tg, db)


async def test_delete_many_names_only_what_is_worth_deleting_again(chat):
    """Старое (`stuck`) Telegram не удалит никогда — его не называют; не удалённое по сети ещё в чате — называют."""
    bot, tg = chat
    old, *ids = [tg.post(CH) for _ in range(4)]
    tg.stuck.add((CH, old))
    assert await tidy.delete_many(bot, CH, [old]) == []            # принятая пачка — удалена целиком
    tg.fail["deleteMessages"] = [RuntimeError("DUMMY")]
    tg.fail["deleteMessage"] = [RuntimeError("DUMMY")]
    assert await tidy.delete_many(bot, CH, [*ids, old]) == [ids[0]]
    assert tg.has(CH, ids[0]) and not any(tg.has(CH, m) for m in ids[1:])


async def test_a_refused_edit_of_a_photo_menu_leaves_exactly_one_menu(chat, db):
    bot, tg = chat
    old = (await bot.send_photo(CH, "DUMMY", caption="✅ a\n\ncard", reply_markup=menu("a"))).message_id
    await db.run(nav.touch, Place(CH), old)
    await show.edit(tg.press(CH, old), db, "next", menu("b"))
    new = nav.live(db, Place(CH))
    assert new != old and tg.alive(CH) == [new] and not tg.has(CH, old) and tg.chats[CH][new]["text"] == "next"


def place_menu(label: str):
    """Клавиатура места: панель разделов, текущий отмечен."""
    return menu(bar.HERE + label)


@pytest.mark.parametrize("keys", [0, 2])
async def test_a_section_opened_from_an_old_message_becomes_the_only_menu(chat, db, keys):
    """Кнопка сообщения прошлого выпуска: раздел встаёт на его место, а прежнее живое меню с выданным им уходит."""
    bot, tg = chat
    live = await live_menu(bot, tg, db)
    given = [await service(tg, db, CH) for _ in range(keys)]
    old = tg.post(CH, "old", menu("x"))
    await show.edit(tg.press(CH, old), db, "section", place_menu("s"))
    assert nav.live(db, Place(CH)) == old and tg.alive(CH) == [old] and not tg.has(CH, live)
    assert not any(tg.has(CH, k) for k in given if k is not None and k < live)


async def test_a_section_over_a_message_that_is_gone_is_the_only_menu_too(chat, db):
    bot, tg = chat
    live, old = await live_menu(bot, tg, db), tg.post(CH, "old", menu("x"))
    press = tg.press(CH, old)
    del tg.chats[CH][old]
    await show.edit(press, db, "section", place_menu("s"))
    new = nav.live(db, Place(CH))
    assert new not in (live, old) and tg.alive(CH) == [new]


async def test_an_answer_under_a_notification_does_not_take_the_menu_away(chat, db):
    """Правка без панели — не место: живым остаётся прежнее меню."""
    bot, tg = chat
    live, note = await live_menu(bot, tg, db), tg.post(CH, "note", menu("x"))
    await show.edit(tg.press(CH, note), db, "done", None)
    assert nav.live(db, Place(CH)) == live and tg.has(CH, live)
