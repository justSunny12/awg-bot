"""Лента снимка: каждая строка формата — из своего метода aiogram над подставным чатом, номера — свои в
каждом чате и сквозные по шагам, в запись идёт только последний шаг.

Цена ошибки: лента, которая путает номера или молчит о правке удалённого и втором ответе на нажатие,
даёт эталон, совпадающий с 4.2.0 при другом поведении бота; неизвестный метод, выпавший молча, прячет
новый вызов от сравнения.
"""
from __future__ import annotations

import pytest
from aiogram.exceptions import TelegramBadRequest
from aiogram.methods import GetChat, SetMyCommands
from aiogram.types import CopyTextButton, InlineKeyboardButton, InlineKeyboardMarkup

from awgbot.bot.place import Place
from awgbot.bot.tg import rich as tg_rich
from awgbot.render.textfmt import fit, rich
from tests5.bot._chat import NOT_FOUND_EDIT, telegram
from tests5.bot.screens.kit import checks
from tests5.bot.screens.kit.tape import OVER, Call, Record, Tape, UnknownMethod, is_menu, markup_lines, page_lines, serialize

CH, PEER = 1000, 7


def kb(*rows: list[tuple[str, str]]) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=t, callback_data=d) for t, d in row] for row in rows])


def heads(rec: Record) -> list[str]:
    return [c.head for c in rec.calls]


@pytest.fixture
def chat():
    bot, tg = telegram()
    menu = tg.post(CH, "меню", kb([("👥 Пользователи", "m:users")]))
    tape = Tape(tg, CH, {PEER: "пользователь"})
    return bot, tg, tape, menu


async def test_every_line_kind_comes_from_its_own_method(chat):
    bot, tg, tape, menu = chat
    tape.step("> press m:users", pressed=menu)
    sent = await bot.send_message(CH, "<b>Список</b>\nдва", reply_markup=kb([("⬅️ В меню", "m:main")]))
    await bot.edit_message_text("правка", chat_id=CH, message_id=menu, reply_markup=kb([("a", "m:a")]))
    await bot.edit_message_reply_markup(chat_id=CH, message_id=menu, reply_markup=kb([("b", "m:b")]))
    await bot.edit_message_reply_markup(chat_id=CH, message_id=sent.message_id, reply_markup=None)
    extra = await bot.send_message(CH, "x")
    await bot.delete_message(CH, sent.message_id)
    await bot.delete_messages(CH, [extra.message_id, menu])
    await bot.answer_callback_query("q1", text="Сохранено")
    await bot.answer_callback_query("q2", text="Нельзя", show_alert=True)
    await bot.answer_callback_query("q3")
    await bot.answer_callback_query("q3", text="ещё раз")
    await bot.answer_callback_query("q2")
    rec = tape.record()
    assert rec.action == "> press m:users"
    assert heads(rec) == ["+ send #2", "= edit #1", "= markup #1", "- markup off #2", "+ send #3", "- delete #2",
                          "- delete #3", "- delete #1", "~ Сохранено", "~! Нельзя", "~ (пустой ответ)",
                          "~ (повторный ответ) ещё раз", "~ (повторный ответ)"]
    assert rec.calls[0].body == "<b>Список</b>\nдва", "тело — текст HTML как ушёл"
    assert rec.calls[8].toast == "Сохранено" and rec.calls[11].toast is None


async def test_each_chat_has_its_own_numbering_and_a_foreign_chat_is_labelled(chat):
    bot, tg, tape, menu = chat
    tape.step("> press m:users", pressed=menu)
    await bot.send_message(PEER, "уведомление", reply_markup=kb([("Скрыть", "hd")]))
    await bot.send_message(77, "y")
    await bot.edit_message_reply_markup(chat_id=PEER, message_id=tg.alive(PEER)[0], reply_markup=None)
    await bot.send_message(PEER, "второе")
    await bot.send_message(CH, "z")
    assert heads(tape.record()) == ["+ send #1 → чат пользователь", "+ send #1 → чат tg 77",
                                    "- markup off #1 → чат пользователь", "+ send #2 → чат пользователь", "+ send #2"]


async def test_pressing_a_menu_the_bot_sent_in_the_previous_step_keeps_its_number():
    bot, tg = telegram()
    tape = Tape(tg, CH)
    said = tg.says(CH, "/start")
    tape.step("> /start", person=said.message_id)
    sent = await bot.send_message(CH, "главная", reply_markup=kb([("⬅️ В меню", "m:main")]))
    tape.step("> press m:main", pressed=sent.message_id)
    await bot.edit_message_text("снова главная", chat_id=CH, message_id=sent.message_id)
    assert heads(tape.record()) == ["= edit #2"]


async def test_only_the_last_step_is_recorded_and_numbers_run_through_the_steps(chat):
    bot, tg, tape, menu = chat
    tape.step("> press m:users", pressed=menu)
    await bot.send_message(CH, "введи число", reply_markup=kb([("⬅️ Отмена", "m:main")]))
    await bot.answer_callback_query("q1")
    said = tg.says(CH, "5")
    tape.step("> text «5»", person=said.message_id)
    await bot.delete_message(CH, said.message_id)
    await bot.send_message(CH, "готово")
    await bot.answer_callback_query("q1")
    rec = tape.record()
    assert rec.action == "> text «5»"
    assert heads(rec) == ["- delete #3", "+ send #4", "~ (повторный ответ)"]
    assert [c.head for c in rec.everything] == ["+ send #2", "~ (пустой ответ)", *heads(rec)]


async def test_the_first_message_of_the_person_is_number_one():
    bot, tg = telegram()
    tape = Tape(tg, CH)
    said = tg.says(CH, "/start")
    tape.step("> /start", person=said.message_id)
    await bot.send_message(CH, "привет")
    await bot.delete_message(CH, said.message_id)
    assert heads(tape.record()) == ["+ send #2", "- delete #1"]


async def test_a_step_without_calls_records_nothing(chat):
    bot, tg, tape, menu = chat
    tape.step("> press m:users", pressed=menu)
    await bot.send_message(CH, "x")
    tape.step("> press m:none")
    rec = tape.record()
    assert rec.calls == [] and [c.head for c in rec.everything] == ["+ send #2"]


async def test_an_edit_of_a_deleted_message_is_a_refusal_line_and_not_a_limit_problem(chat):
    bot, tg, tape, menu = chat
    tape.step("> press m:users", pressed=menu)
    await bot.delete_message(CH, menu)
    with pytest.raises(TelegramBadRequest):
        await bot.edit_message_text("новый", chat_id=CH, message_id=menu)
    with pytest.raises(TelegramBadRequest):
        await bot.edit_message_reply_markup(chat_id=CH, message_id=menu, reply_markup=None)
    rec = tape.record()
    assert heads(rec) == ["- delete #1", "! правка удалённого #1 — отказ", "! правка удалённого #1 — отказ"]
    assert checks.problems("adm.x", rec) == []


async def test_a_refusal_ordered_before_the_step_keeps_the_numbers(chat):
    bot, tg, tape, menu = chat
    tg.fail["sendMessage"] = ["Forbidden: bot was blocked by the user"]
    tg.fail["editMessageText"] = [NOT_FOUND_EDIT, "Bad Request: can't parse entities"]
    tape.step("> press m:users", pressed=menu)
    with pytest.raises(TelegramBadRequest):
        await bot.send_message(PEER, "уведомление")
    await bot.send_message(PEER, "повтор")
    for _ in range(2):
        with pytest.raises(TelegramBadRequest):
            await bot.edit_message_text("x", chat_id=CH, message_id=menu)
    await bot.send_message(CH, "дальше")
    assert heads(tape.record()) == [
        "! sendMessage → чат пользователь — отказ: Forbidden: bot was blocked by the user",
        "+ send #1 → чат пользователь", "! правка удалённого #1 — отказ",
        "! editMessageText #1 — отказ: Bad Request: can't parse entities", "+ send #2"]


async def test_a_refusal_ordered_inside_a_step_is_a_stand_error(chat):
    bot, tg, tape, menu = chat
    tape.step("> press m:users", pressed=menu)
    tg.fail["sendMessage"] = ["Forbidden: bot was blocked by the user"]
    with pytest.raises(TelegramBadRequest):
        await bot.send_message(CH, "x")
    with pytest.raises(AssertionError, match="очередь отказов sendMessage"):
        tape.record()


async def test_a_message_of_the_person_not_named_in_the_step_breaks_the_count(chat):
    bot, tg, tape, menu = chat
    tape.step("> press m:users", pressed=menu)
    tg.says(CH, "5")
    await bot.send_message(CH, "x")
    with pytest.raises(AssertionError, match="не сводит номера"):
        tape.record()


async def test_an_unknown_method_fails_with_its_name_and_leaves_its_line(chat):
    bot, tg, tape, menu = chat
    tape.step("> press m:users", pressed=menu)
    with pytest.raises(AttributeError):
        await bot(GetChat(chat_id=CH))
    with pytest.raises(UnknownMethod, match="getChat"):
        tape.record()
    assert heads(tape.record()) == ["? getChat"]


async def test_a_caption_edit_is_a_caption_line_with_its_buttons():
    bot, tg = telegram()
    photo = (await bot.send_photo(CH, "DUMMY", caption="фото", reply_markup=kb([("a", "m:a")]))).message_id
    tape = Tape(tg, CH)
    tape.step("> press m:a", pressed=photo)
    await bot.edit_message_caption(chat_id=CH, message_id=photo, caption="✅ ok", reply_markup=kb([("Скрыть", "hd")]))
    await bot.edit_message_caption(chat_id=CH, message_id=photo, caption="✅ ok")
    rec = tape.record()
    assert heads(rec) == ["= caption #1", "= caption #1"]
    assert rec.calls[0].body == "✅ ok" and rec.calls[0].caption and rec.calls[1].markup is None


async def test_service_methods_leave_no_line(chat):
    bot, tg, tape, menu = chat
    tape.step("> press m:users", pressed=menu)
    tg.calls.append(("setMyCommands", SetMyCommands(commands=[])))
    await bot.send_message(CH, "x")
    assert heads(tape.record()) == ["+ send #2"]


async def test_history_before_the_tape_is_not_taken_for_new_messages():
    bot, tg = telegram()
    await bot.send_message(CH, "давнее")
    menu = tg.post(CH, "меню", kb([("a", "m:a")]))
    tape = Tape(tg, CH)
    tape.step("> press m:a", pressed=menu)
    await bot.send_message(CH, "новое")
    assert heads(tape.record()) == ["+ send #2"]


async def test_the_live_menu_follows_menus_and_ignores_hide_only(chat):
    bot, tg, tape, menu = chat
    tape.step("> press m:users", pressed=menu)
    m2 = await bot.send_message(CH, "меню", reply_markup=kb([("👥 Пользователи", "m:users")]))
    await bot.send_message(CH, "✅ Готово", reply_markup=kb([("Скрыть", "hd")]))
    await bot.send_message(PEER, "чужое", reply_markup=kb([("a", "m:a")]))
    tape.record()
    assert tape.nav == m2.message_id and tape.number(CH, m2.message_id) == 2


async def test_buttons_url_copy_text_and_red_serialize_in_the_reference_form(chat):
    bot, tg, tape, menu = chat
    markup = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="⬅️ Отмена", callback_data="m:main"),
         InlineKeyboardButton(text="🗑 Удалить", callback_data="d:del:7", style="danger")],
        [InlineKeyboardButton(text="📖 Инструкция", url="https://example.org/x")],
        [InlineKeyboardButton(text="📋 Скопировать", copy_text=CopyTextButton(text="Привет!\nЖми ссылку"))]])
    tape.step("> press d:ask:7", pressed=menu)
    await bot.edit_message_reply_markup(chat_id=CH, message_id=menu, reply_markup=None)
    await bot.send_message(CH, "Удалить <b>iPhone</b>?\nНазад не вернуть", reply_markup=markup)
    await bot.answer_callback_query("q1", text="Готово", show_alert=True)
    assert serialize("cl.dev.del", "подтверждение", tape.record()) == (
        "### cl.dev.del — подтверждение\n"
        "> press d:ask:7\n"
        "- markup off #1\n"
        "+ send #2\n"
        "Удалить <b>iPhone</b>?\n"
        "Назад не вернуть\n"
        "  [⬅️ Отмена | m:main] [🗑 Удалить | d:del:7 | красная]\n"
        "  [📖 Инструкция | https://example.org/x]\n"
        "  [📋 Скопировать | copy:Привет!\\nЖми ссылку]\n"
        "~! Готово\n")


def test_serialize_writes_a_title_less_header_and_skips_toast_bodies():
    rec = Record(action="> call ping", calls=[Call("~ x", body="не печатается", toast="x"), Call("- delete #2")])
    assert serialize("adm.ev", "", rec) == "### adm.ev\n> call ping\n~ x\n- delete #2\n"
    assert markup_lines(None) == []


async def test_after_an_input_under_an_open_dialog_the_live_menu_is_one_and_the_step_input_is_next():
    """Подготовка кончилась вводом: живое меню #1, служебные по порядку выдачи, ввод шага — следующий; кончилась
    нажатием — меню под нажатием #1, как было."""
    bot, tg = telegram()
    prompt = tg.post(CH, "приглашение", kb([("➡️", "c:keep:1")]))
    said = tg.says(CH, "-").message_id
    second = tg.post(CH, "приглашение 2", kb([("➡️", "c:keep:1")]))
    tape = Tape(tg, CH, known=(prompt, said, second))
    step = tg.says(CH, "15.10.2027").message_id
    tape.step("> text «15.10.2027»", person=step)
    assert tape.nav == prompt
    assert [tape.number(CH, m) for m in (prompt, said, second, step)] == [1, 2, 3, 4]
    pressed = Tape(tg, CH, menu=second)
    assert pressed.nav == second and pressed.number(CH, second) == 1


# ── богатое сообщение ────────────────────────────────────────────────────────
PATH = rich.path(fit.Step("Главная", "m:main"), fit.Step("Телефон"))
HOST = PATH + rich.facts([("a", "1"), ("b", rich.word("2", "x:b"))]) + rich.fold("кат · 3", rich.para(rich.word("в", "x:f"))) \
    + rich.row(rich.button("Имя", "x:n"))
ASK = (rich.quote("<b>Удалить?</b>", "совсем"), rich.row(rich.button("🗑 Удалить", "x:y", "danger"), rich.button("✖️ Отмена", "x:c")))
BAR = kb([("🏠", "m:main"), ("📱", "m:devices")])


def printed(rec: Record) -> list[str]:
    return serialize("cl.x", "", rec).split("\n")[2:-1]


async def test_a_page_is_printed_by_blocks_and_the_lines_make_the_html_again(chat):
    bot, tg, tape, menu = chat
    tape.step("> press m:users", pressed=menu)
    await tg_rich.edit(bot, CH, menu, HOST, BAR)
    await tg_rich.send(bot, Place(CH), HOST, None)
    rec = tape.record()
    assert heads(rec) == ["= edit #1", "+ send #2"] and all(c.page for c in rec.calls)
    lines = page_lines(HOST)
    assert "".join(lines) == HOST and lines[0] == PATH and len([x for x in lines if x.startswith("<tr>")]) == 2
    assert printed(rec) == ["= edit #1", *lines, *markup_lines(BAR), "+ send #2", *lines]


async def test_a_layer_over_the_same_screen_names_the_host_and_prints_itself(chat):
    bot, tg, tape, menu = chat
    tape.step("> press m:users", pressed=menu)
    await tg_rich.edit(bot, CH, menu, HOST, BAR)
    tape.step("> press x:f", pressed=menu)
    await tg_rich.edit(bot, CH, menu, rich.layered(rich.reopened(HOST, HOST, "x:f"), *ASK), None)
    assert printed(tape.record()) == ["= edit #1", OVER + "Главная › Телефон · раскрыто: кат · 3", *page_lines("".join(ASK))]
    assert tape.nav == menu, "слой — живое меню и без панели"


async def test_a_layer_over_a_changed_screen_prints_the_whole_host(chat):
    bot, tg, tape, menu = chat
    tape.step("> press m:users", pressed=menu)
    await tg_rich.edit(bot, CH, menu, HOST, BAR)
    await tg_rich.edit(bot, CH, menu, rich.layered(HOST.replace(">1<", ">9<"), *ASK), None)
    assert printed(tape.record())[-len(page_lines(HOST)) - 4:] \
        == ["= edit #1", *page_lines(rich.layered(HOST.replace(">1<", ">9<"), *ASK))]


async def test_a_layer_that_changes_over_the_same_host_keeps_the_host_short(chat):
    bot, tg, tape, menu = chat
    tape.step("> press m:users", pressed=menu)
    await tg_rich.edit(bot, CH, menu, rich.layered(HOST, *ASK), None)
    tape.step("> text «x»", person=tg.says(CH, "x").message_id)
    await tg_rich.edit(bot, CH, menu, rich.layered(HOST, rich.para("⚠️"), *ASK), None)
    assert printed(tape.record())[1] == OVER + "Главная › Телефон"


async def test_a_host_that_stood_before_the_tape_is_known():
    bot, tg = telegram()
    menu = tg.post(CH, HOST, BAR, rich=True)
    tape = Tape(tg, CH)
    tape.step("> press x:n", pressed=menu)
    await tg_rich.edit(bot, CH, menu, rich.layered(HOST, *ASK), None)
    assert printed(tape.record())[1].startswith(OVER)


def test_a_newline_in_a_page_is_a_fault_of_the_code():
    with pytest.raises(AssertionError):
        page_lines(rich.para("a") + "\n")


def test_a_notification_with_a_door_is_no_menu():
    assert not is_menu(kb([("Скрыть", "hd")]), rich.para(rich.go("cl-1", "a")))
    assert is_menu(None, rich.layered(HOST, *ASK))
