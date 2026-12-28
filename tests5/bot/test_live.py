"""Живые сообщения долгих действий (`bot/live.py`): одно сообщение на ключ в чате.

Цена ошибки: ход набора, рассыпанный на десятки сообщений; новый процесс бота, начавший ход заново вторым
сообщением; закрытый ключ, чья запись перехватывает следующий ход; строка начала хода, обогнавшая ответ
действия и легшая новым сообщением рядом с нажатой кнопкой; построитель, читающий содержимое от имени адаптера, —
показ того, чего человек видеть не вправе.
"""
from __future__ import annotations

import logging
from dataclasses import replace
from datetime import datetime, timezone

import pytest

from aiogram.methods import EditMessageText, SendMessage

from awgbot.bot import live
from awgbot.bot.events.compose import Note
from awgbot.bot.events.actions import hide_only
from awgbot.bot.events.reads import Denied
from awgbot.bot.lists import msgs
from awgbot.bot.place import Place
from awgbot.bot.store import live as records
from awgbot.bot.store import open_store
from awgbot.bot.tg.send import Sent
from awgbot.render.textfmt import rich
from tests5.bot._agent import sockdir  # noqa: F401 — фикстура
from tests5.bot._live import Rig, bot, db, line, msg, pace, who  # noqa: F401 — фикстура db
from tests5.kit.tg import Tg, bad, ok

NOTE = Note("шаг", None, False)


@pytest.fixture(autouse=True)
def _bare_fleet(monkeypatch):
    """Ключи `fleet:` здесь — образец ключа без построителя; построитель хода набора, если его модуль уже загружен в
    процессе, читал бы через связь с агентом, которой у этих тестов нет."""
    monkeypatch.setattr(live, "_builders", {k: b for k, b in live._builders.items() if k != "fleet"})


def _during(action, then):
    """Ответ Telegram, пока идёт запрос, успевает случиться `action` (ответ действия, строка закрытия)."""
    async def reply(tg, bot_, method):
        await action()
        return await then(tg, bot_, method)
    return reply


def _tg(*mids: int) -> Tg:
    return Tg().on("sendMessage", *[ok(msg(m)) for m in mids]).on("editMessageText", ok(msg(mids[0])))


async def _go(tg, db, ev, note=NOTE, chat=77, link=None):
    return await live.deliver(link, bot(tg), db, Place(chat), ev, note, pace=pace())


async def test_the_first_line_sends_and_the_next_ones_edit_the_same_message(db):
    tg = _tg(500)
    assert (await _go(tg, db, line("fleet:5", 1))).message == 500
    await _go(tg, db, line("fleet:5", 2), Note("шаг 2", None, False))
    await _go(tg, db, line("fleet:5", 3), Note("шаг 3", None, False))
    assert tg.names() == ["sendMessage", "editMessageText", "editMessageText"]
    edits = [m for m in tg.sent if isinstance(m, EditMessageText)]
    assert [m.message_id for m in edits] == [500, 500] and [m.text for m in edits] == ["шаг 2", "шаг 3"]
    assert records.of(db, "fleet:5", 77) == 500


async def test_live_end_edits_and_drops_the_record_and_the_next_key_is_new(db):
    tg = Tg().on("sendMessage", ok(msg(500)), ok(msg(501))).on("editMessageText", ok(msg(500)))
    await _go(tg, db, line("fleet:5", 1))
    sent = await _go(tg, db, line("fleet:5", 2, end=True))
    assert sent.done and records.of(db, "fleet:5", 77) is None
    await _go(tg, db, line("fleet:6", 3))
    assert tg.names() == ["sendMessage", "editMessageText", "sendMessage"]
    assert records.of(db, "fleet:6", 77) == 501


async def test_a_record_survives_a_new_process(tmp_path):
    first = open_store(tmp_path)
    await _go(_tg(500), first, line("tkey:2:9", 1))
    first.close()
    second = open_store(tmp_path)
    try:
        tg = _tg(999)
        await _go(tg, second, line("tkey:2:9", 2))
        assert tg.names() == ["editMessageText"] and tg.sent[0].message_id == 500
    finally:
        second.close()


async def test_not_modified_is_success_and_keeps_the_record(db):
    tg = Tg().on("sendMessage", ok(msg(500))).on("editMessageText", bad("Bad Request: message is not modified"))
    await _go(tg, db, line("q:dns", 1))
    sent = await _go(tg, db, line("q:dns", 2))
    assert sent.done and records.of(db, "q:dns", 77) == 500
    assert sent.message == 500, "у итога живого ключа есть номер сообщения"


async def test_a_deleted_message_is_delivered_with_a_journal_line_and_the_record_stays(db, caplog):
    tg = Tg().on("sendMessage", ok(msg(500))).on("editMessageText", bad("Bad Request: message to edit not found"))
    await _go(tg, db, line("fleet:5", 1))
    with caplog.at_level(logging.INFO, logger="awgbot.bot.live"):
        sent = await _go(tg, db, line("fleet:5", 2))
    assert isinstance(sent, Sent) and sent.done
    assert records.of(db, "fleet:5", 77) == 500
    assert any(r.name == "awgbot.bot.live" for r in caplog.records)
    assert tg.names() == ["sendMessage", "editMessageText"], "удалённое сообщение не заменено новым посреди хода"


async def test_the_first_message_sounds_as_the_queue_said(db):
    tg = _tg(500)
    await _go(tg, db, line("fleet:5", 1, quiet=True), Note("шаг", None, True))
    await _go(tg, db, line("fleet:7", 2), Note("шаг", None, False))
    sends = [m for m in tg.sent if isinstance(m, SendMessage)]
    assert [m.disable_notification for m in sends] == [True, False]


async def test_unparsed_markup_is_retried_as_the_fallback_line(db):
    tg = Tg().on("sendMessage", bad("Bad Request: can't parse entities: x"), ok(msg(500)))
    sent = await _go(tg, db, line("fleet:5", 1), Note("<b>шаг", None, False))
    assert sent.done and len(tg.sent) == 2 and tg.sent[1].text != "<b>шаг"
    assert records.of(db, "fleet:5", 77) == 500


async def test_a_refused_send_keeps_no_record(db):
    tg = Tg().on("sendMessage", bad("Bad Request: chat not found"))
    sent = await _go(tg, db, line("fleet:5", 1))
    assert isinstance(sent, Sent) and sent.outcome == "other" and records.of(db, "fleet:5", 77) is None


async def test_a_line_earlier_than_the_action_answer_lands_in_the_pressed_message(db):
    tg = _tg(999)
    live.expect(db, 77, 300, "fleet")
    await _go(tg, db, line("fleet:5", 1))
    assert tg.names() == ["editMessageText"] and tg.sent[0].message_id == 300
    await live.bind(db, "fleet:5", 77, 300, at="2026-11-05T14:05:01+03:00")
    await _go(tg, db, line("fleet:5", 2))
    assert [m.message_id for m in tg.sent] == [300, 300]
    assert records.of(db, "fleet:5", 77) == 300


async def test_an_answer_before_the_line_binds_and_the_line_edits(db):
    tg = _tg(999)
    live.expect(db, 77, 300, "tkey")
    await live.bind(db, "tkey:2:9", 77, 300, at="2026-11-05T14:05:01+03:00")
    await _go(tg, db, line("tkey:2:9", 1))
    assert tg.names() == ["editMessageText"] and tg.sent[0].message_id == 300


async def test_a_cancelled_wait_leaves_the_line_to_a_new_message(db):
    tg = _tg(500)
    live.expect(db, 77, 300, "fleet")
    assert live.cancel(db, 77, "fleet") is True
    await _go(tg, db, line("fleet:5", 1))
    assert tg.names() == ["sendMessage"]


async def test_a_wait_taken_by_a_line_is_not_ours_to_cancel(db):
    # строка хода, начатого другим администратором, легла в ждущее сообщение: отказ поверх неё затёр бы чужой ход
    live.expect(db, 77, 300, "fleet")
    await _go(_tg(999), db, line("fleet:5", 1))
    assert live.cancel(db, 77, "fleet") is False


async def test_a_wait_nobody_cancelled_does_not_last_for_days(db, monkeypatch):
    tg, at = _tg(500), [0.0]
    monkeypatch.setattr(live, "clock", lambda: at[0])
    live.expect(db, 77, 300, "fleet")
    at[0] = live.WAIT_S + 1
    await _go(tg, db, line("fleet:5", 1))
    assert tg.names() == ["sendMessage"]


async def test_a_wait_is_per_chat_and_kind(db):
    tg = _tg(500)
    live.expect(db, 78, 300, "fleet")
    live.expect(db, 77, 301, "tkey")
    await _go(tg, db, line("fleet:5", 1))
    assert tg.names() == ["sendMessage"]


async def test_a_key_closed_before_the_answer_leaves_no_record(db):
    tg = _tg(999)
    live.expect(db, 77, 300, "tkey")
    await _go(tg, db, line("tkey:2:9", 1, end=True))
    await live.bind(db, "tkey:2:9", 77, 300, at="2026-11-05T14:05:01+03:00")
    assert records.of(db, "tkey:2:9", 77) is None


async def test_a_failed_edit_of_the_waiting_message_keeps_the_wait(db):
    tg = Tg().on("editMessageText", bad("Bad Request: chat not found"), ok(msg(300)))
    live.expect(db, 77, 300, "fleet")
    first = await _go(tg, db, line("fleet:5", 1))
    assert isinstance(first, Sent) and first.outcome == "other"
    await _go(tg, db, line("fleet:5", 1))
    assert [m.message_id for m in tg.sent] == [300, 300] and records.of(db, "fleet:5", 77) == 300


async def test_the_builder_of_the_key_kind_replaces_the_note(db):
    async def build(link, chat, event, note):
        return replace(note, text=f"ход {event.live}")
    live.register("tfleet", build)
    tg = _tg(500)
    await _go(tg, db, line("tfleet:5", 1))
    assert tg.sent[0].text == "ход tfleet:5"


async def test_each_admin_chat_gets_its_message_and_its_builder_reads_on_its_behalf(db, sockdir):
    rig = Rig(sockdir)
    rig.identity.answer_with("get", who)

    async def build(link, chat, event, note):
        await rig.read()
        return replace(note, text=f"чат {chat}")
    live.register("tjoin", build)
    tg = Tg().on("sendMessage", ok(msg(500, 77)), ok(msg(600, 78)))
    async with rig:
        for chat in (77, 78):
            await _go(tg, db, line("tjoin:1:1", 1), chat=chat, link=rig.link)
    assert records.of(db, "tjoin:1:1", 77) == 500 and records.of(db, "tjoin:1:1", 78) == 600
    assert rig.by("identity.get") == ["telegram:77", "telegram:78"]
    assert [m.chat_id for m in tg.sent] == [77, 78]


async def test_a_denied_builder_read_hides_the_line_from_that_chat(db, sockdir):
    rig = Rig(sockdir)
    rig.identity.refuse("get", "denied", {"why": "role"})

    async def build(link, chat, event, note):
        await rig.read()
        return note
    live.register("tq", build)
    tg = _tg(500)
    async with rig:
        got = await _go(tg, db, line("tq:dns", 1), link=rig.link)
    assert isinstance(got, Denied) and tg.sent == [] and records.of(db, "tq:dns", 77) is None


async def test_the_record_is_read_from_the_base_each_time(db):
    tg = Tg().on("sendMessage", ok(msg(500)), ok(msg(501))).on("editMessageText", ok(msg(700)))
    await _go(tg, db, line("fleet:5", 1))
    records.bind(db, "fleet:5", 77, 700, "2026-11-05T14:05:01+03:00")      # запись сменилась мимо процесса
    await _go(tg, db, line("fleet:5", 2))
    records.unbind(db, "fleet:5", 77)                                      # вытеснена потолком
    await _go(tg, db, line("fleet:5", 3))
    assert tg.names() == ["sendMessage", "editMessageText", "sendMessage"] and tg.sent[1].message_id == 700


async def test_an_answer_during_a_failed_edit_does_not_bring_the_wait_back(db):
    tg = Tg().on("editMessageText", _during(lambda: live.bind(db, "fleet:5", 77, 300, at="2026-11-05T14:05:01+03:00"),
                                            bad("Bad Request: chat not found"))).on("sendMessage", ok(msg(900)))
    live.expect(db, 77, 300, "fleet")
    first = await _go(tg, db, line("fleet:5", 1))
    assert isinstance(first, Sent) and first.outcome == "other"
    await _go(tg, db, line("fleet:6", 2))
    assert tg.names() == ["editMessageText", "sendMessage"], "ожидание ответом уже снято"


async def test_an_answer_during_the_closing_edit_leaves_no_record(db):
    tg = Tg().on("editMessageText", _during(lambda: live.bind(db, "tkey:2:9", 77, 300,
                                                              at="2026-11-05T14:05:01+03:00"), ok(msg(300))))
    live.expect(db, 77, 300, "tkey")
    sent = await _go(tg, db, line("tkey:2:9", 1, end=True))
    assert sent.done and records.of(db, "tkey:2:9", 77) is None


async def test_a_repeated_key_after_its_close_gets_a_new_record_and_a_late_answer_lands(db):
    tg = Tg().on("sendMessage", ok(msg(500)), ok(msg(501))).on("editMessageText", ok(msg(500)))
    await _go(tg, db, line("q:link", 1))
    await _go(tg, db, line("q:link", 2, end=True))
    await _go(tg, db, line("q:link", 3))
    assert records.of(db, "q:link", 77) == 501
    await live.bind(db, "q:link", 77, 300, at="2026-11-05T14:05:01+03:00")
    assert records.of(db, "q:link", 77) == 300


async def test_a_key_answered_in_another_chat_does_not_take_this_chat_wait(db):
    tg = Tg().on("sendMessage", ok(msg(900, 77))).on("editMessageText", ok(msg(300, 77)))
    live.expect(db, 77, 300, "tkey")
    live.expect(db, 78, 400, "tkey")
    await live.bind(db, "tkey:2:2", 78, 400, at="2026-11-05T14:05:01+03:00")
    await _go(tg, db, line("tkey:2:2", 1), chat=77)
    await _go(tg, db, line("tkey:1:1", 2), chat=77)
    assert tg.names() == ["sendMessage", "editMessageText"] and tg.sent[1].message_id == 300
    assert records.of(db, "tkey:2:2", 77) == 900 and records.of(db, "tkey:1:1", 77) == 300


async def test_a_key_shown_first_in_another_chat_still_takes_the_wait(db):
    tg = Tg().on("sendMessage", ok(msg(600, 78))).on("editMessageText", ok(msg(300, 77)))
    live.expect(db, 77, 300, "tkey")
    await _go(tg, db, line("tkey:1:1", 1), chat=78)
    await _go(tg, db, line("tkey:1:1", 1), chat=77)
    assert tg.names() == ["sendMessage", "editMessageText"] and tg.sent[1].message_id == 300


@pytest.mark.parametrize("code", ["failed", "unavailable"])
async def test_a_failed_builder_read_shows_the_line_as_composed(db, sockdir, caplog, code):
    rig = Rig(sockdir)
    rig.identity.refuse("get", code, {"why": "DUMMY"})

    async def build(link, chat, event, note):
        await rig.read()
        return replace(note, text="построено")
    live.register("tf" + code, build)
    tg = _tg(500)
    async with rig:
        with caplog.at_level(logging.WARNING, logger="awgbot.bot.live"):
            got = await _go(tg, db, line(f"tf{code}:1", 1), link=rig.link)
    assert isinstance(got, Sent) and got.done and tg.sent[0].text == NOTE.text
    assert any(code in r.getMessage() for r in caplog.records if r.name == "awgbot.bot.live")


async def test_a_kind_without_a_run_number_takes_a_second_run_into_its_own_message(db):  # noqa: F811
    """Развёртывание: ключ и есть вид. Память о закрытии прежнего хода не должна отдать исход нового новым сообщением —
    «разворачиваю…» осталось бы в чате навсегда."""
    tg = Tg().on("editMessageText", ok(msg(300)), ok(msg(310)))
    for n, message in ((1, 300), (2, 310)):
        live.expect(db, 77, message, "tonce")
        await live.bind(db, "tonce", 77, message, at="2026-11-05T14:05:01+03:00")
        assert records.of(db, "tonce", 77) == message
        await _go(tg, db, line("tonce", n, end=True))
    assert [m.message_id for m in tg.sent] == [300, 310]


async def test_the_end_of_a_run_comes_anew_when_its_message_is_gone(db):
    """Сообщение хода скрыли, а итог (откат не удался) — последнее, что о нём скажут: правкой он не пришёл бы."""
    tg = Tg().on("sendMessage", ok(msg(500)), ok(msg(501))) \
        .on("editMessageText", bad("Bad Request: message to edit not found"))
    await _go(tg, db, line("fleet:5", 1))
    sent = await _go(tg, db, line("fleet:5", 2, end=True))
    assert tg.names() == ["sendMessage", "editMessageText", "sendMessage"]
    assert isinstance(sent, Sent) and sent.done and sent.message == 501
    assert records.of(db, "fleet:5", 77) is None


# ── та же правка второй раз ──────────────────────────────────────────────────
NOW = datetime(2026, 11, 5, 11, 5, tzinfo=timezone.utc)
DOOR = rich.go("gw-1", "gw1")                 # строка хоста хода несёт дверь: по ней текст и лежит в записи сообщения
SHOWN = Note(rich.para(f"шаг {DOOR}"), hide_only(), False)
NEXT = replace(SHOWN, text=rich.para(f"шаг 2 {DOOR}"))


def _counted(tg, db):
    """Бот с учётом сообщений, как у процесса: что в сообщении стоит, помнит запись."""
    made = bot(tg)
    msgs.attach(made, db, spawn=lambda job: job.close(), now=lambda: NOW)
    return made


def _fresh(mid: int = 500):
    return {**msg(mid), "date": int(NOW.timestamp())}


async def test_an_edit_that_changes_nothing_is_not_sent(db):
    """Строк у шага больше, чем видимых перемен: сообщение правится, когда меняются текст или кнопки."""
    tg = Tg().on("sendRichMessage", ok(_fresh())).on("editMessageText", ok(_fresh()))
    made = _counted(tg, db)

    async def go(seq, note, end=False):
        return await live.deliver(None, made, db, Place(77), line("fleet:5", seq, end=end), note, pace=pace())
    await go(1, SHOWN)
    again = await go(2, SHOWN)
    assert again.done and again.message == 500 and tg.names() == ["sendRichMessage"], "та же правка ушла второй раз"
    await go(3, NEXT)
    await go(4, NEXT)
    assert tg.names() == ["sendRichMessage", "editMessageText"]
    await go(5, replace(NEXT, markup=None))
    assert tg.names().count("editMessageText") == 2, "сменились одни кнопки — правка нужна"
    assert records.of(db, "fleet:5", 77) == 500


async def test_a_message_edited_by_someone_else_gets_the_same_line_again(db):
    tg = Tg().on("sendRichMessage", ok(_fresh())).on("editMessageText", ok(_fresh()))
    made = _counted(tg, db)
    await live.deliver(None, made, db, Place(77), line("fleet:5", 1), SHOWN, pace=pace())
    await made.edit_message_text(text="другое", chat_id=77, message_id=500, reply_markup=hide_only())
    await live.deliver(None, made, db, Place(77), line("fleet:5", 2), SHOWN, pace=pace())
    assert tg.sent[-1].rich_message.html == SHOWN.text, "сообщение осталось чужим"


async def test_the_result_is_sent_even_when_it_looks_the_same(db):
    """Удалённое человеком сообщение узнаётся только отказом правки: итог, который не послали, не увидел бы никто."""
    tg = Tg().on("sendRichMessage", ok(_fresh()), ok(_fresh(501))) \
        .on("editMessageText", bad("Bad Request: message to edit not found"))
    made = _counted(tg, db)
    await live.deliver(None, made, db, Place(77), line("fleet:5", 1), SHOWN, pace=pace())
    sent = await live.deliver(None, made, db, Place(77), line("fleet:5", 2, end=True), SHOWN, pace=pace())
    assert sent.message == 501 and tg.names() == ["sendRichMessage", "editMessageText", "sendRichMessage"]
