"""Прежнее меню уходит (`lists/msgs/retire` через помощники показа) на настоящем `Bot` с посредником учёта: новое меню
ниже — прежнее удалено; Telegram не дал — остаётся текстом без кнопок, и под ним, и в нём самом; уведомление с
исполненным действием теряет только клавиатуру.

Цена ошибки: меню, оставшееся с кнопками в тексте, — два меню в чате, нажатие в верхнем открывает прошлое состояние;
уведомление, потерявшее двери, — открыть названное нечем.
"""
from __future__ import annotations

import pytest

from awgbot.bot import show
from awgbot.bot.place import Place
from awgbot.bot.store import nav
from awgbot.bot.tg import refusals
from awgbot.render.textfmt import rich as blocks
from tests5.bot._chat import CANT_DELETE, NOT_FOUND_DELETE, PARSE, flood, network
from tests5.bot._msgs import CHAT, MENU, Rig

HERE = Place(CHAT)
DOOR = blocks.go("cl-3", "Ксюша")
RICH = blocks.para(DOOR) + blocks.row(blocks.button("➕ Профиль", "m:add"))
BARE = "<p>Ксюша</p>"


@pytest.fixture
def rig(tmp_path, monkeypatch):
    r = Rig(tmp_path, monkeypatch)
    yield r
    r.close()


async def shown(rig: Rig, text: str) -> int:
    return int(await rig.run(show.send_menu_to(rig.bot, rig.db, HERE, text, MENU)))


@pytest.mark.parametrize("text", ["🌐 Свои сайты", RICH])
@pytest.mark.parametrize("how", ["send", "press"])
async def test_the_previous_menu_is_deleted_with_its_record(rig, how, text):
    old = await shown(rig, text)
    if how == "send":
        new = await shown(rig, "main")
    else:
        new = await rig.send("уведомление")
        await rig.run(show.edit_nav(rig.tg.press(CHAT, new), rig.db, "card", MENU))
    assert not rig.tg.has(CHAT, old) and rig.rec(old) is None
    assert rig.tg.alive(CHAT) == [new] == [nav.live(rig.db, HERE)]


@pytest.mark.parametrize("err", [CANT_DELETE, network, flood(5)])
async def test_a_menu_telegram_did_not_delete_stays_without_buttons_in_its_text_and_below(rig, err):
    old = await shown(rig, RICH)
    rig.tg.refuse("deleteMessage", err, mid=old)
    new = await shown(rig, "main")
    assert rig.text(old) == BARE and rig.tg.chats[CHAT][old]["rich"] and rig.tg.alive(CHAT) == [new]
    assert rig.rec(old) is None, "кнопок в тексте нет — держать запись незачем"


async def test_a_plain_menu_telegram_did_not_delete_loses_its_keyboard(rig):
    old = await shown(rig, "🌐 Свои сайты")
    rig.tg.refuse("deleteMessage", CANT_DELETE, mid=old)
    new = await shown(rig, "main")
    assert rig.text(old) == "🌐 Свои сайты" and rig.tg.alive(CHAT) == [new]
    assert [n for n, _ in rig.edits(old)] == ["editMessageReplyMarkup"]


async def test_a_text_that_could_not_be_edited_still_loses_the_keyboard(rig):
    old = await shown(rig, RICH)
    rig.tg.refuse("deleteMessage", CANT_DELETE, mid=old)
    rig.tg.refuse("editMessageText", PARSE, mid=old)
    await shown(rig, "main")
    assert rig.tg.chats[CHAT][old]["kb"] is None and rig.text(old) == RICH      # кнопки в тексте без правки текста не снять


async def test_a_menu_already_gone_from_the_chat_is_not_edited(rig):
    old = await shown(rig, RICH)
    del rig.tg.chats[CHAT][old]
    await shown(rig, "main")
    assert rig.edits(old) == [] and refusals.DELETE_GONE in NOT_FOUND_DELETE


async def test_a_layer_goes_away_with_the_buttons(rig):
    old = await shown(rig, blocks.layered(RICH, blocks.quote("Удалить?")))
    await rig.run(show.mute(rig.bot, rig.db, CHAT, old))
    assert rig.text(old) == BARE


async def test_a_note_with_a_done_action_keeps_its_doors(rig):
    note = await rig.send_rich(blocks.para(DOOR), MENU)
    await rig.run(show.dim(rig.bot, CHAT, note))
    assert rig.text(note) == blocks.para(DOOR) and rig.kb(note) is None
