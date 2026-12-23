"""Файлы в ленте: анимация, документ и фото — отправки наравне с текстом: номера сводятся одним счётчиком, строка
`+ <вид> #N` несёт подпись и кнопки, провал — строкой отказа; разбор эталона узнаёт строку файла вызовом, а не
хвостом прежнего. Лента без файлов — та же, что до файлов.

Цена ошибки: QR или файл конфигурации, выпавший из эталона, номера, съехавшие на сообщение после файла, или строка
файла, приклеенная к прежнему удалению, — эталон совпадает с 4.2.0 при другом поведении бота.
"""
from __future__ import annotations

import pytest
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, InputMediaPhoto

from tests5.bot._chat import telegram
from tests5.bot.screens.kit import catalog
from tests5.bot.screens.kit.tape import Tape, UnknownMethod, serialize

CH, PEER = 1000, 7


def kb(*pairs: tuple[str, str]) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=t, callback_data=d)] for t, d in pairs])


@pytest.fixture
def chat():
    bot, tg = telegram()
    menu = tg.post(CH, "меню", kb(("🔳 QR", "m:gen_qr")))
    return bot, tg, Tape(tg, CH, {PEER: "пользователь"}), menu


async def test_texts_and_files_share_one_count_and_files_carry_caption_and_buttons(chat):
    bot, tg, tape, menu = chat
    tape.step("> press m:gen_qr", pressed=menu)
    await bot.delete_message(CH, menu)
    await bot.send_animation(CH, "DUMMY", caption="🔳 QR", reply_markup=kb(("⬅️ В меню", "m:main")))
    await bot.send_message(CH, "текст")
    await bot.send_document(PEER, "DUMMY", caption="📄 файл")
    await bot.send_photo(CH, "DUMMY")
    await bot.send_message(PEER, "после файла")
    rec = tape.record()
    assert [c.head for c in rec.calls] == ["- delete #1", "+ animation #2", "+ send #3", "+ document #1 → чат пользователь",
                                           "+ photo #4", "+ send #2 → чат пользователь"]
    qr, photo = rec.calls[1], rec.calls[4]
    assert (qr.body, qr.caption) == ("🔳 QR", True) and qr.markup is not None
    assert (photo.body, photo.caption) == (None, True), "файл без подписи — без строки тела"


async def test_a_file_with_a_menu_becomes_the_live_menu(chat):
    bot, tg, tape, menu = chat
    tape.step("> press m:gen_qr", pressed=menu)
    sent = await bot.send_animation(CH, "DUMMY", caption="🔳 QR", reply_markup=kb(("⬅️ В меню", "m:main")))
    await bot.send_document(CH, "DUMMY", caption="📄", reply_markup=kb(("Скрыть", "hd")))
    tape.record()
    assert tape.nav == sent.message_id


async def test_a_refused_file_is_a_refusal_line_and_keeps_the_numbers(chat):
    bot, tg, tape, menu = chat
    tg.fail["sendDocument"] = ["Bad Request: file is too big"]
    tape.step("> press m:gen_qr", pressed=menu)
    with pytest.raises(TelegramBadRequest):
        await bot.send_document(PEER, "DUMMY", caption="📄")
    await bot.send_message(CH, "дальше")
    assert [c.head for c in tape.record().calls] == [
        "! sendDocument → чат пользователь — отказ: Bad Request: file is too big", "+ send #2"]


async def test_a_tape_without_files_is_the_same_as_before(chat):
    bot, tg, tape, menu = chat
    tape.step("> press m:gen_qr", pressed=menu)
    await bot.edit_message_text("<b>Выбор</b>", chat_id=CH, message_id=menu, reply_markup=kb(("iPhone", "d:gen_qr:1")))
    await bot.send_message(PEER, "уведомление", reply_markup=kb(("Скрыть", "hd")))
    await bot.send_message(CH, "ещё")
    await bot.delete_message(CH, menu)
    await bot.answer_callback_query("q1")
    assert serialize("adm.x", "выбор", tape.record()) == (
        "### adm.x — выбор\n"
        "> press m:gen_qr\n"
        "= edit #1\n"
        "<b>Выбор</b>\n"
        "  [iPhone | d:gen_qr:1]\n"
        "+ send #1 → чат пользователь\n"
        "уведомление\n"
        "  [Скрыть | hd]\n"
        "+ send #2\n"
        "ещё\n"
        "- delete #1\n"
        "~ (пустой ответ)\n")


@pytest.mark.parametrize("kind", ["animation", "document", "photo"])
def test_the_reference_reader_takes_a_file_line_for_a_call_after_a_delete(kind):
    block = (f"### adm.gen.x — файл\n> press d:gen_x:1\n- delete #1\n+ {kind} #2\n🔳 подпись\n  [⬅️ В меню | m:main]\n"
             f"+ {kind} #1 → чат админ\nчужое\n~ (пустой ответ)\n")
    _, streams = catalog.streams(block)
    assert streams[""] == [["- delete #1"], [f"+ {kind} #2", "🔳 подпись", "  [⬅️ В меню | m:main]"],
                           ["~ (пустой ответ)"]]
    assert streams["админ"] == [[f"+ {kind} #1 → чат админ", "чужое"]]


async def test_a_serialized_file_step_reads_back_as_the_same_calls(chat):
    bot, tg, tape, menu = chat
    tape.step("> press m:gen_qr", pressed=menu)
    await bot.delete_message(CH, menu)
    await bot.send_animation(CH, "DUMMY", caption="🔳 QR", reply_markup=kb(("⬅️ В меню", "m:main")))
    block = serialize("adm.gen.qr", "QR", tape.record())
    _, streams = catalog.streams(block)
    assert [call[0] for call in streams[""]] == ["- delete #1", "+ animation #2"]


async def test_an_unknown_sending_method_is_named_before_the_numbers_are_reconciled(chat):
    bot, tg, tape, menu = chat
    tape.step("> press m:gen_qr", pressed=menu)
    await bot.send_video(CH, "DUMMY", caption="видео")
    with pytest.raises(UnknownMethod, match="sendVideo"):
        tape.record()


async def test_an_album_takes_its_numbers_and_a_picture_in_place_is_a_line_with_its_caption(chat):
    bot, tg, tape, menu = chat
    tape.step("> press bc:x", pressed=menu)
    await bot.send_media_group(CH, [InputMediaPhoto(media="a", caption="подпись"), InputMediaPhoto(media="b")])
    await bot.edit_message_media(InputMediaPhoto(media="c", caption="шаг"), chat_id=CH, message_id=menu,
                                 reply_markup=kb(("Далее", "g:apple:1:0:")))
    await bot.send_message(CH, "ниже")
    block = serialize("adm.bc.x", "альбом", tape.record())
    assert block == ("### adm.bc.x — альбом\n> press bc:x\n+ album #2…#3\nподпись\n= media #1\nшаг\n"
                     "  [Далее | g:apple:1:0:]\n+ send #4\nниже\n")
    assert [call[0] for call in catalog.streams(block)[1][""]] == ["+ album #2…#3", "= media #1", "+ send #4"]
