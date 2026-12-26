"""Посредник учёта (`lists/msgs/watch`) на настоящем `Bot` и временной базе: что после отправки, правки и
удаления оказалось в записи сообщения и в снимке.

Цена ошибки: запись без текста после метки «-n» — правка ссылки вернула бы текст без метки; `sent` по часам хоста,
а не из ответа Telegram, — «Скрыть» снимется не через сутки; запись, пережившая правку без ссылки, — такт поправит
уже другой экран; снимок, не отпущенный после правки, — заново его не показать; `deleteMessages`, снявший запись, —
ссылка неудалённого умрёт без правки; отказ отправки, привязавший снимок, — повтор привяжет его к пустому месту;
отказ разметки, снявший запись, — сообщение без снятия «Скрыть»; сбой базы, уронивший отправку, — человек не
получает сообщение; подпись мимо учёта — ссылка в ней умирает с отметкой.
"""
from __future__ import annotations

import logging
import sqlite3
from datetime import timedelta

import pytest
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError
from aiogram.types import InputMediaPhoto

from awgbot.bot.lists import msgs
from awgbot.bot.store import expiry, snaps
from awgbot.bot.store import msgs as records
from awgbot.bot.tg import rich
from awgbot.render.textfmt import rich as blocks
from tests5.bot import _chat
from tests5.bot._msgs import CHAT, EXTEND, HIDE, MENU, OTHER, T0, Rig, kb_json


@pytest.fixture
def rig(tmp_path, monkeypatch):
    r = Rig(tmp_path, monkeypatch)
    yield r
    r.close()


def _hours(h: float) -> timedelta:
    return timedelta(hours=h)


# ── отправка ──

async def test_a_sent_link_is_recorded_with_the_text_after_the_new_mark_and_its_keyboard(rig):
    key = rig.snap()
    text = "⚠️ Не доставлено: Боря " + rig.link(key, new=True)
    mid = await rig.send(text)
    rec = rig.rec(mid)
    assert rec is not None and rec.html == text and f"-{key}-n" in rec.html
    assert rec.keys == (key,) and rec.kb == kb_json(HIDE) and not rec.cap
    assert rig.row(key) == (mid, "")


async def test_sent_is_the_date_of_the_telegram_answer(rig):
    rig.tg.date = T0 - _hours(3)
    mid = await rig.send("✅ Готово")
    rec = rig.rec(mid)
    assert rec is not None and expiry.parse(rec.sent) == T0 - _hours(3)
    assert rec.keys == () and rec.html == ""


async def test_a_message_with_no_link_and_no_hide_leaves_no_record(rig):
    await rig.send("📋 <b>Свои сайты</b>", MENU)
    await rig.send("просто текст", None)
    assert records.all(rig.db) == []


async def test_a_not_html_send_leaves_no_record(rig):
    key = rig.snap()
    await rig.run(rig.bot.send_message(CHAT, "x " + rig.link(key), reply_markup=HIDE, parse_mode="MarkdownV2"))
    assert records.all(rig.db) == [] and rig.row(key) == (0, "")


async def test_own_heal_requests_are_not_recorded(rig):
    token = msgs.OWN.set(True)
    try:
        await rig.send("✅ Готово")
    finally:
        msgs.OWN.reset(token)
    assert records.all(rig.db) == []


# ── правка и удаление ──

async def test_an_in_place_edit_without_link_drops_the_record_and_frees_the_snapshot(rig):
    key = rig.snap()
    mid = await rig.send("⚠️ Не добавлено: " + rig.link(key), MENU)
    await rig.run(rig.bot.edit_message_text("📋 <b>Свои сайты</b> · 3", chat_id=CHAT, message_id=mid,
                                            reply_markup=MENU))
    assert rig.rec(mid) is None and rig.row(key) == (0, "")
    assert isinstance(snaps.get(rig.db, key, CHAT, now=rig.now), snaps.Snap)


async def test_a_keyboard_edit_updates_kb_and_hide_gone_without_other_reasons_drops_the_record(rig):
    key = rig.snap()
    a = await rig.send("Итог " + rig.link(key, new=True), EXTEND)
    b = await rig.send("⏱ Подписка истекает", EXTEND)
    await rig.run(rig.bot.edit_message_reply_markup(chat_id=CHAT, message_id=a, reply_markup=HIDE))
    assert rig.rec(a).kb == kb_json(HIDE)
    await rig.run(rig.bot.edit_message_reply_markup(chat_id=CHAT, message_id=a, reply_markup=None))
    rec = rig.rec(a)
    assert rec is not None and rec.kb == "" and rec.keys == (key,)
    await rig.run(rig.bot.edit_message_reply_markup(chat_id=CHAT, message_id=b, reply_markup=None))
    assert rig.rec(b) is None


async def test_hide_put_on_by_a_keyboard_edit_starts_a_record_with_sent_from_the_answer(rig):
    rig.tg.date = T0 - _hours(5)
    mid = await rig.send("✅ Обновлено", MENU)
    assert rig.rec(mid) is None
    await rig.run(rig.bot.edit_message_reply_markup(chat_id=CHAT, message_id=mid, reply_markup=HIDE))
    rec = rig.rec(mid)
    assert rec is not None and rec.kb == kb_json(HIDE) and expiry.parse(rec.sent) == T0 - _hours(5)


async def test_delete_message_drops_the_record_and_its_snapshots_without_a_mark(rig):
    k1, k2 = rig.snap(), rig.snap()
    mid = await rig.send(f"Итог {rig.link(k1)} и {rig.link(k2)}")
    await rig.run(rig.bot.delete_message(CHAT, mid))
    assert rig.rec(mid) is None and rig.row(k1) is None and rig.row(k2) is None


async def test_delete_messages_in_a_batch_keeps_the_record(rig):
    key = rig.snap()
    mid = await rig.send("Итог " + rig.link(key))
    await rig.run(rig.bot.delete_messages(CHAT, [mid]))
    assert rig.rec(mid) is not None and rig.row(key) == (mid, "")


async def test_a_link_to_a_snapshot_of_another_chat_binds_nothing(rig):
    key = rig.snap(OTHER)
    mid = await rig.send("Объявление " + rig.link(key))
    assert rig.row(key) == (0, "") and rig.rec(mid).keys == ()


# ── отказы и сбой базы ──

async def test_a_refused_send_binds_nothing(rig):
    key = rig.snap()
    rig.tg.refuse("sendMessage", _chat.forbidden)
    with pytest.raises(TelegramForbiddenError):
        await rig.send("Итог " + rig.link(key))
    assert rig.row(key) == (0, "") and records.all(rig.db) == []


async def test_a_database_failure_does_not_break_the_send(rig, monkeypatch, caplog):
    def locked(*a, **k):
        raise sqlite3.OperationalError("database is locked")
    monkeypatch.setattr(records, "put", locked)
    key = rig.snap()
    with caplog.at_level(logging.WARNING):
        mid = await rig.send("Итог " + rig.link(key))
    assert rig.tg.has(CHAT, mid) and "запись сообщения не обновлена" in caplog.text


@pytest.mark.parametrize("why", [_chat.NOT_FOUND_EDIT, _chat.CANT_EDIT, _chat.ID_INVALID])
async def test_a_refusal_for_a_gone_message_releases_the_record_and_a_resent_screen_binds(rig, why):
    key = rig.snap()
    a = await rig.send("Итог " + rig.link(key), MENU)
    rig.tg.refuse("editMessageText", why, mid=a)
    with pytest.raises(TelegramBadRequest):
        await rig.run(rig.bot.edit_message_text("Итог " + rig.link(key), chat_id=CHAT, message_id=a))
    assert rig.rec(a) is None and rig.row(key) == (0, "")
    b = await rig.send("Итог " + rig.link(key), MENU)
    assert rig.row(key) == (b, "")


@pytest.mark.parametrize("why", [_chat.PARSE, _chat.TOO_LONG])
async def test_another_edit_refusal_keeps_the_record_of_the_message_still_in_chat(rig, why, caplog):
    key = rig.snap()
    a = await rig.send("Итог " + rig.link(key))
    rig.tg.refuse("editMessageText", why, mid=a)
    with caplog.at_level(logging.INFO), pytest.raises(TelegramBadRequest):
        await rig.run(rig.bot.edit_message_text("<x>", chat_id=CHAT, message_id=a))
    assert rig.rec(a).keys == (key,) and rig.row(key) == (a, "")
    assert "запись цела" in caplog.text


async def test_a_not_modified_refusal_keeps_the_record(rig):
    key = rig.snap()
    text = "Итог " + rig.link(key)
    a = await rig.send(text)
    with pytest.raises(TelegramBadRequest):
        await rig.run(rig.bot.edit_message_text(text, chat_id=CHAT, message_id=a, reply_markup=HIDE))
    assert rig.rec(a).keys == (key,)


# ── «Скрыть», поставленная правкой на старое сообщение ──

@pytest.mark.parametrize("how", ["text", "markup"])
async def test_lone_hide_put_on_a_three_day_old_message_by_an_edit_is_taken_off_at_once(rig, how):
    rig.tg.date = T0 - _hours(72)
    mid = await rig.send("📋 <b>Свои сайты</b>", MENU)
    if how == "text":
        await rig.run(rig.bot.edit_message_text("🚚 Переезд начат", chat_id=CHAT, message_id=mid, reply_markup=HIDE))
    else:
        await rig.run(rig.bot.edit_message_reply_markup(chat_id=CHAT, message_id=mid, reply_markup=HIDE))
    assert len(rig.edits(mid)) == 2 and rig.edits(mid)[-1][0] == "editMessageReplyMarkup"
    assert rig.kb(mid) is None and rig.rec(mid) is None


@pytest.mark.parametrize("hours, stays", [(30, True), (37, True), (38, False)])
async def test_hide_on_an_old_message_stays_while_the_tick_can_take_it_off_in_time(rig, hours, stays):
    """14:05 UTC+3, такт — завтра к 00:06 (через 10 ч 01 мин); после 48 часов «Скрыть» не удалит."""
    rig.tg.date = T0 - _hours(hours)
    mid = await rig.send("🚚 Переезд", MENU)
    await rig.run(rig.bot.edit_message_reply_markup(chat_id=CHAT, message_id=mid, reply_markup=HIDE))
    assert (len(rig.edits(mid)) == 1) is stays
    assert (rig.rec(mid) is not None) is stays


async def test_hide_age_follows_the_display_zone(rig):
    """Тот же возраст в UTC: такт к 00:06 UTC — через 13 ч 01 мин, 37 часам к нему уже за предел."""
    from awgbot.bot.store import meta
    meta.set_zone(rig.db, "UTC")
    rig.tg.date = T0 - _hours(37)
    mid = await rig.send("🚚 Переезд", MENU)
    await rig.run(rig.bot.edit_message_reply_markup(chat_id=CHAT, message_id=mid, reply_markup=HIDE))
    assert rig.rec(mid) is None and rig.kb(mid) is None


async def test_extend_and_hide_put_on_an_old_message_keeps_only_extend(rig):
    rig.tg.date = T0 - _hours(72)
    mid = await rig.send("⏱ Подписка истекает", MENU)
    await rig.run(rig.bot.edit_message_reply_markup(chat_id=CHAT, message_id=mid, reply_markup=EXTEND))
    kb = rig.kb(mid)
    assert len(rig.edits(mid)) == 2 and [[b.callback_data for b in r] for r in kb.inline_keyboard] == [["ext:take:5"]]
    assert rig.rec(mid) is None


async def test_hide_put_on_a_fresh_message_by_an_edit_stays(rig):
    rig.tg.date = T0 - _hours(1 / 60)
    mid = await rig.send("📋 <b>Свои сайты</b>", MENU)
    await rig.run(rig.bot.edit_message_text("🚚 Переезд начат", chat_id=CHAT, message_id=mid, reply_markup=HIDE))
    assert rig.edits(mid) == [("editMessageText", mid)] and rig.rec(mid).kb == kb_json(HIDE)


async def test_a_send_with_an_old_telegram_date_is_not_checked_for_hide_age(rig):
    rig.tg.date = T0 - _hours(72)
    mid = await rig.send("✅ Готово")
    assert rig.edits(mid) == [] and rig.rec(mid) is not None


# ── подписи ──

async def test_a_photo_caption_with_a_link_and_hide_is_recorded_as_a_caption(rig):
    key = rig.snap()
    cap = "📣 Не доставлено " + rig.link(key)
    mid = (await rig.run(rig.bot.send_photo(CHAT, "DUMMYPHOTO", caption=cap, reply_markup=HIDE))).message_id
    rec = rig.rec(mid)
    assert rec is not None and rec.cap and rec.html == cap and rec.keys == (key,) and rig.row(key) == (mid, "")


async def test_a_document_caption_with_hide_only_is_recorded_and_the_caption_edit_updates_it(rig):
    mid = (await rig.run(rig.bot.send_document(CHAT, "DUMMYDOC", caption="📦 Копия", reply_markup=HIDE))).message_id
    assert rig.rec(mid).cap
    key = rig.snap()
    await rig.run(rig.bot.edit_message_caption(chat_id=CHAT, message_id=mid, caption="📦 " + rig.link(key),
                                               reply_markup=HIDE))
    assert rig.rec(mid).keys == (key,) and rig.rec(mid).cap


async def test_a_media_group_leaves_no_record(rig):
    key = rig.snap()
    await rig.run(rig.bot.send_media_group(CHAT, [InputMediaPhoto(media="DUMMYPHOTO", caption=rig.link(key))]))
    assert records.all(rig.db) == [] and rig.row(key) == (0, "")


async def test_hide_put_on_an_old_photo_by_a_caption_edit_is_taken_off_at_once(rig):
    rig.tg.date = T0 - _hours(72)
    mid = (await rig.run(rig.bot.send_photo(CHAT, "DUMMYPHOTO", caption="📣", reply_markup=MENU))).message_id
    await rig.run(rig.bot.edit_message_caption(chat_id=CHAT, message_id=mid, caption="🚚", reply_markup=HIDE))
    assert rig.edits(mid)[-1][0] == "editMessageReplyMarkup" and rig.kb(mid) is None and rig.rec(mid) is None


# ── отказ правки обработчику: подпись, сбой базы, чат не числом ──

async def test_a_not_found_refusal_of_a_caption_edit_drops_the_record_and_releases_the_snapshot(rig):
    key = rig.snap()
    mid = (await rig.run(rig.bot.send_photo(CHAT, "DUMMYPHOTO", caption="📣 " + rig.link(key),
                                            reply_markup=HIDE))).message_id
    rig.tg.refuse("editMessageCaption", _chat.NOT_FOUND_EDIT, mid=mid)
    with pytest.raises(TelegramBadRequest):
        await rig.run(rig.bot.edit_message_caption(chat_id=CHAT, message_id=mid, caption="📣 " + rig.link(key)))
    assert rig.rec(mid) is None and rig.row(key) == (0, "")


async def test_a_database_failure_while_handling_a_refusal_lets_the_refusal_through(rig, caplog):
    key = rig.snap()
    a = await rig.send("Итог " + rig.link(key), MENU)

    def locked(*a, **k):
        raise sqlite3.OperationalError("database is locked")
    rig.tg.refuse("editMessageText", _chat.NOT_FOUND_EDIT, mid=a)
    with pytest.MonkeyPatch.context() as mp, caplog.at_level(logging.WARNING), \
            pytest.raises(TelegramBadRequest) as got:
        mp.setattr(records, "get", locked)
        await rig.run(rig.bot.edit_message_text("Итог", chat_id=CHAT, message_id=a))
    assert "not found" in got.value.message and "не снята после отказа правки" in caplog.text
    assert rig.rec(a).keys == (key,)


async def test_an_edit_with_a_chat_name_is_not_accounted_and_its_refusal_is_not_replaced(rig):
    key = rig.snap()
    a = await rig.send("Итог " + rig.link(key))

    def untouchable(*a, **k):
        raise AssertionError("база тронута")
    rig.tg.refuse("editMessageText", _chat.NOT_FOUND_EDIT)
    with pytest.MonkeyPatch.context() as mp, pytest.raises(TelegramBadRequest) as got:
        for name in ("get", "forget", "put", "set_kb"):
            mp.setattr(records, name, untouchable)
        await rig.run(rig.bot.edit_message_text("x", chat_id="@chan", message_id=a))
    assert "not found" in got.value.message
    assert rig.rec(a).keys == (key,) and rig.row(key) == (a, "")


async def test_the_journal_carries_the_class_of_an_edit_refusal_not_its_text(rig, caplog):
    key = rig.snap()
    a = await rig.send("Итог " + rig.link(key))
    rig.tg.refuse("editMessageText", _chat.PARSE + " DUMMY", mid=a)
    with caplog.at_level(logging.INFO), pytest.raises(TelegramBadRequest):
        await rig.run(rig.bot.edit_message_text("<x>", chat_id=CHAT, message_id=a))
    assert "запись цела" in caplog.text and "DUMMY" not in caplog.text


# ── богатое сообщение ──

async def test_a_sent_rich_message_is_recorded_by_its_body_and_keyboard(rig):
    key = rig.snap()
    body = blocks.para(rig.door(key, new=True))
    mid = await rig.send_rich(body)
    rec = rig.rec(mid)
    assert rec is not None and (rec.html, rec.keys, rec.kb, rec.cap) == (body, (key,), kb_json(HIDE), False)
    assert rig.row(key) == (mid, "")


async def test_a_rich_message_is_recorded_while_there_are_buttons_in_its_text(rig):
    """По записи меню гаснет текстом без кнопок и узнаётся блок, в котором нажали."""
    body = blocks.para(blocks.go("cl-7", "a"))
    mid = await rig.send_rich(body, MENU)
    assert rig.rec(mid).html == body and rig.rec(mid).keys == ()
    await rig.run(rich.edit(rig.bot, CHAT, mid, blocks.para("a"), MENU))
    assert rig.rec(mid) is None


async def test_a_rich_edit_moves_the_record_to_the_new_body(rig):
    k1, k2 = rig.snap(), rig.snap()
    mid = await rig.send_rich(blocks.para(rig.door(k1)), MENU)
    body = blocks.para(rig.door(k2))
    await rig.run(rich.edit(rig.bot, CHAT, mid, body, MENU))
    assert (rig.rec(mid).html, rig.rec(mid).keys) == (body, (k2,)) and rig.row(k1) == (0, "")
    await rig.run(rich.edit(rig.bot, CHAT, mid, blocks.para("a"), MENU))
    assert rig.rec(mid) is None and rig.row(k2) == (0, "")


async def test_the_command_that_connects_a_gateway_never_reaches_the_base(rig):
    """В команде — закрытый ключ линка: ни в записи, ни в байтах файла базы (он уезжает в снимок данных обновления)."""
    secret = "AWGJ1.DUMMYDUMMYDUMMY"
    text = f'<pre>curl … --join {secret}</pre><tg-button type="callback_data" data="x">Отмена</tg-button>'
    mid = await rig.send_rich(text, None)
    await rig.run(rich.edit(rig.bot, CHAT, mid, text + "<p>строка хода</p>", None))
    rec = rig.rec(mid)
    assert rec is None or secret not in rec.html
    files = [p for p in rig.db.path.parent.iterdir() if p.is_file()]
    assert files and not [p.name for p in files if secret.encode() in p.read_bytes()]
