"""Прежнее меню гаснет (`lists/msgs/retire` через помощники показа) на настоящем `Bot` с посредником учёта:
меню с итогом первой строкой при новом меню ниже становится следом из одного итога с «Скрыть»; без итога —
гаснет, как прежде; меню, у которого «Скрыть» не дожила бы до такта, — итог без кнопок; правка не вышла —
кнопки прочь, итог записи снят; подпись правится как подпись; присланный заново после отказа правки экран —
живое меню со своим итогом.

Цена ошибки: меню с итогом, погашенное целиком, — итог тонет в старом экране; след без «Скрыть» — убрать его
нельзя; «Скрыть», которая не доживёт до такта, после 48 часов не удаляет; ссылка итога без «-n» — нажатая из
следа, она перерисовала бы живое меню ниже; отказ правки, оставивший кнопки, — два живых меню; у следа в
записи остался итог — следующее гашение тронет его снова.
"""
from __future__ import annotations

from datetime import timedelta
from typing import Any

import pytest

from awgbot.bot import links, show
from awgbot.bot.lists import msgs as tracked
from awgbot.bot.place import Place
from awgbot.bot.store import nav
from awgbot.bot.store import msgs as records
from tests5.bot._chat import CANT_EDIT, PARSE, flood, network
from tests5.bot._msgs import CHAT, MENU, T0, Rig

NOTE = "⚠️ Не добавлено"
SCREEN = "🌐 Свои сайты"


@pytest.fixture
def rig(tmp_path, monkeypatch):
    r = Rig(tmp_path, monkeypatch)
    monkeypatch.setattr(tracked, "utc_now", lambda: r.now)
    yield r
    r.close()


def rows(markup: Any) -> list[list[str]] | None:
    if markup is None:
        return None
    return [[b.callback_data for b in row] for row in markup.inline_keyboard]


def menus(rig: Rig) -> list[int]:
    """Сообщения чата с кнопками действия — живые меню."""
    return [m for m in rig.tg.alive(CHAT) if rows(rig.kb(m)) != [["hd"]]]


async def noted_menu(rig: Rig) -> tuple[int, str]:
    note = f"{NOTE} {rig.link(rig.snap())}"
    mid = await rig.run(show.send_menu_to(rig.bot, rig.db, Place(CHAT), SCREEN, MENU, note=note))
    assert rig.text(mid) == f"{note}\n\n{SCREEN}" and rig.rec(mid).note == note       # type: ignore[union-attr]
    return mid, note


@pytest.mark.parametrize("how", ["send", "press"])
async def test_a_menu_with_a_note_becomes_a_trace_of_the_note_with_hide(rig, how):
    old, note = await noted_menu(rig)
    if how == "send":
        new = await rig.run(show.send_menu_to(rig.bot, rig.db, Place(CHAT), "main", MENU))
    else:
        new = await rig.send("уведомление")
        await rig.run(show.edit_nav(rig.tg.press(CHAT, new), rig.db, "card", MENU))
    assert rig.text(old) == links.mark_new(note) and '-n"' in rig.text(old)
    assert rows(rig.kb(old)) == [["hd"]]
    assert rig.rec(old) is not None and rig.rec(old).note == ""                      # type: ignore[union-attr]
    assert menus(rig) == [new] == [nav.live(rig.db, Place(CHAT))]


async def test_a_menu_without_a_note_is_dimmed_as_before(rig):
    old = await rig.run(show.send_menu_to(rig.bot, rig.db, Place(CHAT), SCREEN, MENU))
    new = await rig.run(show.send_menu_to(rig.bot, rig.db, Place(CHAT), "main", MENU))
    assert rig.text(old) == SCREEN and rig.kb(old) is None and menus(rig) == [new]
    assert [n for n, _ in rig.edits(old)] == ["editMessageReplyMarkup"]


@pytest.mark.parametrize("hours, hide", [(2, True), (33.5, True), (34.5, False), (72, False)])
async def test_a_menu_whose_hide_would_not_survive_to_the_tick_becomes_a_trace_without_buttons(rig, hours, hide):
    """Меню отправлено 27.10 в 14:05 (UTC+3); такт — следующая полночь + 6 минут: «Скрыть» ставится, пока к такту
    сообщению меньше 47 ч 30 мин (28.10 весь день), и не ставится с 29.10."""
    old, note = await noted_menu(rig)
    rig.now = T0 + timedelta(hours=hours)
    await rig.run(show.send_menu_to(rig.bot, rig.db, Place(CHAT), "main", MENU))
    assert rig.text(old) == links.mark_new(note)
    assert rows(rig.kb(old)) == ([["hd"]] if hide else None)


async def test_a_refused_trace_edit_drops_the_note_and_the_buttons_as_before(rig):
    old, note = await noted_menu(rig)
    rig.tg.refuse("editMessageText", CANT_EDIT, mid=old)
    new = await rig.run(show.send_menu_to(rig.bot, rig.db, Place(CHAT), "main", MENU))
    assert rig.kb(old) is None and menus(rig) == [new]
    assert rig.rec(old) is None or rig.rec(old).note == ""                           # type: ignore[union-attr]


async def test_a_menu_with_a_caption_becomes_a_trace_by_a_caption_edit(rig):
    sent = await rig.run(rig.bot.send_photo(CHAT, "DUMMY", caption=SCREEN, reply_markup=MENU))
    old = int(sent.message_id)
    await rig.run(rig.db.run(nav.touch, Place(CHAT), old))
    await rig.run(rig.db.run(records.put, CHAT, old, "2026-10-27T14:05:00+03:00", SCREEN, None, [], NOTE, True,
                             now=rig.now))
    await rig.run(show.send_menu_to(rig.bot, rig.db, Place(CHAT), "main", MENU))
    assert [n for n, _ in rig.edits(old)] == ["editMessageCaption"]
    assert rig.text(old) == NOTE and rows(rig.kb(old)) == [["hd"]]


async def test_a_screen_sent_anew_after_a_refused_edit_is_the_live_menu_with_its_note(rig):
    old = await rig.run(show.send_menu_to(rig.bot, rig.db, Place(CHAT), SCREEN, MENU))
    press = rig.tg.press(CHAT, old)
    del rig.tg.chats[CHAT][old]                                                       # человек удалил меню
    await rig.run(show.edit(press, rig.db, "card", MENU, note="✅ Готово"))
    new = nav.live(rig.db, Place(CHAT))
    assert new != old and rig.text(new) == "✅ Готово\n\ncard" and rig.rec(new).note == "✅ Готово"  # type: ignore[union-attr]
    assert menus(rig) == [new]


@pytest.mark.parametrize("err", [PARSE, network, flood(5)])
async def test_a_trace_edit_failing_for_another_reason_drops_the_note_itself_and_keeps_the_record(rig, err):
    """Отказ, после которого посредник запись не снимает (разметка, сеть, 429), — итог снимает само гашение."""
    old, _ = await noted_menu(rig)
    rig.tg.refuse("editMessageText", err, mid=old)
    new = await rig.run(show.send_menu_to(rig.bot, rig.db, Place(CHAT), "main", MENU))
    rec = rig.rec(old)
    assert rec is not None and rec.note == "" and rec.keys
    assert rig.kb(old) is None and menus(rig) == [new]


async def test_show_parts_and_edit_nav_leave_the_note_in_the_record_behind_the_watch(rig):
    mid = await rig.run(show.send_menu_to(rig.bot, rig.db, Place(CHAT), SCREEN, MENU))
    await rig.run(show.show_parts(rig.tg.says(CHAT, "/start x"), rig.db, "card", MENU, note="✅ a"))
    assert rig.text(mid) == "✅ a\n\ncard" and rig.rec(mid).note == "✅ a"             # type: ignore[union-attr]
    await rig.run(show.edit_nav(rig.tg.press(CHAT, mid), rig.db, "card2", MENU, note="✅ b"))
    assert rig.text(mid) == "✅ b\n\ncard2" and rig.rec(mid).note == "✅ b"           # type: ignore[union-attr]
