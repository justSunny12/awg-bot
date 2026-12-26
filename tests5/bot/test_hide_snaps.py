"""«Скрыть» и снимки сообщения (`handlers/hide.py`, `lists/msgs/hide.py`): нажатая «Скрыть» удаляет сообщение,
его снимки и запись тем же действием — и без посредника учёта на сессии; отказ удаления — ничего не снято;
удалённое рукой сообщение теряет снимок, когда правка ссылки получает «not found».

Цена ошибки: снимок скрытого сообщения живёт 30 дней и занимает место в пределе 50 снимков чата; снятые снимки
при неудалённом сообщении — ссылки в чате ведут в «списка больше нет»; запись удалённого рукой сообщения
держит снимок до срока.
"""
from __future__ import annotations

from datetime import timedelta

import pytest
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from awgbot.bot.handlers.hide import on_hide
from awgbot.bot.lists.msgs import scan
from awgbot.bot.store import expiry, open_store, snaps
from awgbot.bot.store import msgs as records
from awgbot.render import chat
from tests5.bot._chat import telegram
from tests5.bot._msgs import CHAT, HIDE, T0, UTC3, Rig

NO_DELETE = "Bad Request: message can't be deleted"


@pytest.fixture
def rig(tmp_path, monkeypatch):
    r = Rig(tmp_path, monkeypatch)
    yield r
    r.close()


async def test_hide_removes_the_message_its_two_snapshots_and_its_record(rig):
    k1, k2 = rig.snap(), rig.snap()
    mid = await rig.send(f"a {rig.link(k1)} b {rig.link(k2)}", HIDE)
    assert rig.rec(mid) is not None and rig.row(k1) == (mid, "")
    await rig.run(on_hide(rig.tg.press(CHAT, mid, "hd"), rig.db))
    assert not rig.tg.has(CHAT, mid) and rig.rec(mid) is None
    assert rig.row(k1) is None and rig.row(k2) is None and rig.tg.toasts == [None]


async def test_the_handler_removes_them_itself_without_the_watch(tmp_path):
    db = open_store(tmp_path / "ui")
    try:
        bot, tg = telegram()
        keys = [snaps.keep(db, CHAT, "⚠️ Не добавлено", ["r.example"] * 8, "", None, 0, lambda left, cut: "",
                           now=T0, tz=UTC3) for _ in range(2)]
        mid = tg.post(CHAT, "x", HIDE)
        assert records.put(db, CHAT, mid, expiry.iso(T0), "x", scan.kb_json(HIDE), keys, "", now=T0)
        await on_hide(tg.press(CHAT, mid, "hd"), db)
        assert not tg.has(CHAT, mid) and records.get(db, CHAT, mid) is None
        with db.read() as cur:
            assert cur.execute("SELECT count(*) FROM ui_snap").fetchone()[0] == 0
    finally:
        db.close()


async def test_a_delete_refused_for_age_is_told_and_the_button_goes(rig):
    """Телеграм не удалит старше двух суток никогда: «Скрыть», которая молчит, жали бы снова и снова."""
    mid = await rig.send("a", InlineKeyboardMarkup(inline_keyboard=[*HIDE.inline_keyboard, [InlineKeyboardButton(text="s", url="https://a.example")]]))
    rig.tg.refuse("deleteMessage", NO_DELETE, mid=mid)
    await rig.run(on_hide(rig.tg.press(CHAT, mid, "hd"), rig.db))
    left = [b for row in rig.tg.chats[CHAT][mid]["kb"].inline_keyboard for b in row]
    assert [b.text for b in left] == ["s"] and rig.tg.toasts == [chat.TOO_OLD]


async def test_a_delete_refused_otherwise_is_silent(rig):
    mid = await rig.send("a", HIDE)
    rig.tg.refuse("deleteMessage", "Bad Request: message to delete not found", mid=mid)
    await rig.run(on_hide(rig.tg.press(CHAT, mid, "hd"), rig.db))
    assert rig.tg.toasts == [None]


async def test_a_refused_delete_removes_nothing(rig):
    k1 = rig.snap()
    mid = await rig.send(f"a {rig.link(k1)}", HIDE)
    rig.tg.refuse("deleteMessage", NO_DELETE, mid=mid)
    await rig.run(on_hide(rig.tg.press(CHAT, mid, "hd"), rig.db))
    assert rig.tg.has(CHAT, mid) and rig.rec(mid) is not None and rig.row(k1) == (mid, "")
    assert rig.tg.toasts == [chat.TOO_OLD]


async def test_a_message_deleted_by_hand_loses_its_snapshot_when_the_link_edit_finds_nothing(rig):
    first = rig.snap()
    mid = await rig.send(f"итог {rig.link(first)}", HIDE)
    del rig.tg.chats[CHAT][mid]                                                       # человек удалил сам
    rig.now = T0 + timedelta(minutes=1)
    await rig.evict_first()
    assert rig.row(first) is None and rig.rec(mid) is None
    assert ("editMessageText", mid) in rig.edits(mid)
