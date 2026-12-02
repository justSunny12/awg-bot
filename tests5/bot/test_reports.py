"""Окна итогов обновления (`live.reports`): живая «⬅️ В меню» — только у последнего окна чата.

Цена ошибки: после цепочки ступеней в чате столько живых «В меню», сколько было ступеней; снятый вместе с
кнопкой текст — потеряна история «какая ступень чем закончилась»; итог, доставленный после нового окна, оставляет
живую кнопку ниже актуальной; одно событие в два чата администраторов снимает кнопку в первом чате — человек
остаётся без «В меню» на свежем итоге.
"""
from __future__ import annotations

from aiogram.methods import EditMessageReplyMarkup

from awgbot.bot import live
from awgbot.bot.store import open_store, report
from tests5.bot._live import bot, db, msg, pace  # noqa: F401 — фикстура db
from tests5.kit.tg import Tg, bad, net, ok

T = "2026-11-05T14:{:02d}:00+03:00"


def _tg() -> Tg:
    return Tg().on("editMessageReplyMarkup", ok(msg(1)))


def _stripped(tg: Tg) -> list[int]:
    return [m.message_id for m in tg.sent if isinstance(m, EditMessageReplyMarkup)]


async def _window(tg, db, chat, message, minute, *, remember=True):
    await live.reports(bot(tg), db, chat, message, at=T.format(minute), pace=pace(), remember=remember)


async def test_only_the_last_window_keeps_its_button_and_texts_stay(db):
    tg = _tg()
    for n in (1, 2, 3):
        await _window(tg, db, 77, 500 + n, n)
    assert _stripped(tg) == [501, 502]
    assert all(m.reply_markup is None for m in tg.sent)
    assert tg.names() == ["editMessageReplyMarkup"] * 2, "текст окон не трогается"
    assert report.windows(db) == [(77, 503)]


async def test_one_event_in_two_chats_keeps_both_buttons(db):
    tg = _tg()
    await _window(tg, db, 77, 1, 5)
    await _window(tg, db, 78, 2, 5)
    assert tg.sent == []
    assert report.windows(db) == [(77, 1), (78, 2)]


async def test_a_window_of_another_chat_neither_dismisses_nor_outdates(db):
    tg = _tg()
    await _window(tg, db, 77, 1, 1)
    await _window(tg, db, 78, 2, 9)
    await _window(tg, db, 77, 3, 3)                          # старше окна чата 78, но не своего
    assert [(m.chat_id, m.message_id) for m in tg.sent] == [(77, 1)]
    assert report.windows(db) == [(78, 2), (77, 3)]


async def test_a_late_window_loses_its_button_at_once_and_the_current_one_stays(db):
    tg = _tg()
    await _window(tg, db, 77, 700, 1)
    await _window(tg, db, 77, None, 5)                       # объявлено новое окно без своей «В меню»
    await _window(tg, db, 77, 701, 2)                        # итог ступени дошёл позже
    assert _stripped(tg) == [700, 701]
    assert report.windows(db) == []


async def test_a_late_window_does_not_dismiss_the_newer_one(db):
    tg = _tg()
    await _window(tg, db, 77, 800, 9)
    await _window(tg, db, 77, 799, 3)
    assert _stripped(tg) == [799] and report.windows(db) == [(77, 800)]


async def test_a_late_announcement_dismisses_nothing(db):
    tg = _tg()
    await _window(tg, db, 77, 800, 9)
    await _window(tg, db, 77, None, 3)
    assert tg.sent == [] and report.windows(db) == [(77, 800)]


async def test_menu_button_dismisses_every_other_update_window(db):
    tg = _tg()
    with db.tx() as cur:                                     # окна, которые ещё не снимались (как в 4.2.0)
        for n in (1, 2, 3):
            cur.execute("INSERT INTO ui_report (chat, message, at) VALUES (77, ?, ?)", (500 + n, T.format(n)))
    await _window(tg, db, 78, 600, 4)
    await _window(tg, db, 77, 503, 3, remember=False)       # «⬅️ В меню» на последнем окне
    assert sorted(_stripped(tg)) == [501, 502], "у нажатого окна кнопку правит сам обработчик"
    assert report.windows(db) == [(78, 600)], "история чата очищена, окна чужого чата целы"
    await _window(tg, db, 77, 504, 2)                        # итог старше нажатого — запоздалый
    assert _stripped(tg)[-1] == 504 and report.windows(db) == [(78, 600)]


async def test_a_failed_strip_is_forgotten_and_does_not_stop_the_window(db):
    tg = Tg().on("editMessageReplyMarkup", bad("Bad Request: message to edit not found"), net(connect=True),
                 ok(msg(1)))
    await _window(tg, db, 77, 1, 1)
    await _window(tg, db, 77, 2, 2)                         # снятие у 1 — сообщения нет
    await _window(tg, db, 77, 3, 3)                         # снятие у 2 — сеть
    assert report.windows(db) == [(77, 3)]
    await _window(tg, db, 77, 4, 4)
    assert _stripped(tg) == [1, 2, 3], "окно с несработавшим снятием снова не снимается"


async def test_at_most_twenty_windows_are_held(db):
    tg = _tg()
    for n in range(25):
        await _window(tg, db, 77, n, n)
    assert len(report.windows(db)) <= report.CAP == 20


async def test_the_mark_survives_a_new_process(tmp_path):
    first = open_store(tmp_path)
    await _window(_tg(), first, 77, 900, 9)
    first.close()
    second = open_store(tmp_path)
    try:
        tg = _tg()
        await _window(tg, second, 77, 899, 2)
        assert _stripped(tg) == [899] and report.windows(second) == [(77, 900)]
    finally:
        second.close()
