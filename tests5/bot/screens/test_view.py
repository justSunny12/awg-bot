"""Проверки богатого сообщения: каждое правило ловит нарушение и пропускает границу.

Цена ошибки: молчащая проверка ставит «проверено» на сообщение, которое Telegram отвергнет целиком, или на экран,
которым нельзя пользоваться; ругающаяся на законный экран будет отключена.
"""
from __future__ import annotations

from typing import Any

import pytest
from aiogram.types import InlineKeyboardMarkup

from awgbot.bot import ui
from awgbot.bot.callbacks import Menu
from awgbot.render import bar
from awgbot.render import chat as chat_words
from awgbot.render.textfmt import fit, rich
from tests5.bot.screens.kit import checks, view
from tests5.bot.screens.kit.tape import Call, Record

PATH = rich.path(fit.Step("Главная", "m:main"), fit.Step("Телефон"))
BAR = ui.rows([(bar.HERE + bar.HOME, Menu(action="here")), ("📱", Menu(action="devices"))])
CANCEL = rich.button(chat_words.CANCEL, "x:c")
WHEN = rich.when(1_800_000_000, "dt", "15.01.27 08:00")


def place(*blocks: str, viewer: bool = True, **kw: Any) -> list[str]:
    return view.page_problems(Call("= edit #1", PATH + "".join(blocks), markup=BAR), viewer=viewer, **kw)


def layer(*blocks: str, markup: InlineKeyboardMarkup | None = None) -> list[str]:
    return view.page_problems(Call("= edit #1", rich.layered(PATH, *blocks), markup=markup))


def bare(html: str) -> list[str]:
    """Сообщение, не место: уведомление, выдача."""
    return view.page_problems(Call("+ send #2", html))


def test_a_full_screen_and_its_layer_pass():
    screen = (rich.para("🟢 <b>Телефон</b> был в сети " + WHEN), rich.facts([("a", "1 · " + rich.word("лимит", "x:l")), (rich.NEST + "b", "2")]),
              rich.fold("кат · 2", rich.facts([("c", rich.go("dev-1", "d"))]), rich.row(rich.button("e", "x:e"))),
              rich.quote("пояснение", "словами", more=True), rich.row(rich.button("f", "x:f"), rich.button("g", "x:g", "danger")))
    assert place(*screen) == []
    assert layer(rich.quote("<b>?</b>"), rich.row(rich.button("🗑 Удалить", "x:y", "danger"), CANCEL)) == []
    assert bare(rich.para("a " + rich.word("b", "x:c"))) == []


@pytest.mark.parametrize("html, what", [
    ("x" + rich.para("a"), "текст вне блока"),
    (rich.para(rich.facts([("a", "b")])), "<table> внутри <p>"),
    (rich.fold("a", rich.fold("b", rich.para("c"))), "<details> внутри <details>"),
    ("<details><p>a</p></details>", "без заголовка"),
    ("<details><summary>" + rich.go("rf", "a") + "</summary></details>", "<tg-button> внутри <summary>"),
    ('<p><tg-button type="callback_data" data="a"><b>x</b></tg-button></p>', "<b> внутри <tg-button>"),
    ('<p><tg-button type="callback_data" data="">x</tg-button></p>', "данные кнопки"),
    ('<p><tg-button type="web_app" data="a">x</tg-button></p>', "вид кнопки"),
    ('<p><tg-button type="callback_data" style="green" data="a">x</tg-button></p>', "стиль кнопки"),
    ('<p><tg-button type="callback_data" data="a"> </tg-button></p>', "без подписи"),
    ("<p>a\nb</p>", "перевод строки"),
    (rich.para("a") * (view.BLOCKS_MAX + 1), "блоков 501"),
    (rich.para("x" * view.HTML_MAX), "длина"),
    ("<table><tr>" + "<td>a</td>" * (view.COLS_MAX + 1) + "</tr></table>", "столбцов 21"),
    ("<p>" + "<b>" * view.DEPTH_MAX + "a" + "</b>" * view.DEPTH_MAX + "</p>", "вложенность"),
])
def test_what_telegram_refuses_is_caught(html, what):
    assert any(what in p for p in bare(html)), bare(html)


@pytest.mark.parametrize("html", [
    rich.para("a") * view.BLOCKS_MAX, rich.para("x" * (view.HTML_MAX - len(rich.para("")))),
    "<table><tr>" + "<td>a</td>" * view.COLS_MAX + "</tr></table>",
    "<p>" + "<b>" * (view.DEPTH_MAX - 1) + "a" + "</b>" * (view.DEPTH_MAX - 1) + "</p>"])
def test_the_limits_of_telegram_pass_themselves(html):
    assert bare(html) == []


def test_a_label_the_phone_cuts_and_a_long_row_are_caught():
    glued = "<tg-button-row>" + rich.button("Перевыпустить ключ", "x:1") + rich.button("b", "x:2") + "</tg-button-row>"
    assert any("срежет" in p for p in bare(glued)) and any("срежет" in p for p in place(rich.fold("a", glued)))
    many = "<tg-button-row>" + "".join(rich.button(".", f"x:{i}") for i in range(view.ROW_MAX + 1)) + "</tg-button-row>"
    assert any("9 кнопок" in p for p in bare(many))


def test_a_cell_takes_one_press_except_the_words_of_the_issue():
    two = rich.word("a", "x:a") + " " + rich.word("b", "x:b")
    assert any("нажимаемых в ячейке 2" in p for p in place(rich.facts([("a", two)])))
    assert any("нажимаемых в ячейке 2" in p for p in place(rich.fold("k", rich.facts([("a", two)]))))
    issue = " · ".join(rich.word(w, f"d:gen_{w}:1") for w in ("link", "qr", "file"))
    assert place(rich.facts([(rich.go("dev-1", "a"), issue)])) == []


# ── место ────────────────────────────────────────────────────────────────────

def test_a_place_starts_with_its_path_in_one_line_or_a_heading():
    def of(html: str) -> list[str]:
        return view.page_problems(Call("= edit #1", html, markup=BAR))
    assert any("не с пути" in p for p in of(rich.para("a"))) and of(rich.head("a")) == []
    room = fit.PATH_MAX - len("Главная" + rich.STEP)
    fine = rich.path(fit.Step("Главная", "m:main"), fit.Step("x" * room))
    assert of(fine) == [] and any("путь 38" in p for p in of(fine.replace("<b>x", "<b>xx")))


def test_a_place_takes_three_folds_and_no_red_in_them():
    fold = rich.fold("a", rich.para("b"))
    assert place(fold * view.FOLDS_MAX) == []
    assert any("блоков 4" in p for p in place(fold * 4))
    assert any("красная кнопка в раскрываемом" in p for p in place(rich.fold("a", rich.row(rich.button("b", "x:b", "danger")))))


def test_red_is_the_last_of_the_last_row():
    red, ok = rich.button("r", "x:r", "danger"), rich.button("o", "x:o")
    assert place(rich.row(ok), rich.row(ok, red)) == []
    for rows in ((rich.row(red, ok),), (rich.row(red), rich.row(ok))):
        assert any("не последняя" in p for p in place(*rows))


@pytest.mark.parametrize("label", ["⬅️ Назад", chat_words.CANCEL])
def test_a_place_has_no_way_back_but_the_path(label):
    assert any("выше ведёт путь" in p for p in place(rich.row(rich.button(label, "x:b"))))


def test_the_height_is_judged_closed_and_with_the_tallest_fold():
    rows = view.CLOSED_MAX - 1                          # строка пути — тоже строка
    assert place(rich.facts([("a", "b")] * rows)) == []
    assert any("высота 17" in p for p in place(rich.facts([("a", "b")] * (rows + 1))))
    def folded(n: int) -> str:
        return rich.fold("a", rich.facts([("a", "b")] * n))
    room = view.OPEN_MAX - 3                            # путь и два заголовка
    assert place(folded(room), folded(room)) == []
    assert any("/ 25 строк" in p for p in place(folded(room + 1), folded(1)))


def test_a_long_line_takes_as_many_lines_as_the_phone_gives_it():
    of = view.tree(rich.para("x" * (view.WIDE + 1), "y") + rich.facts([("a", "b" * view.CELLS)]) + rich.head("a")).nodes
    assert view.height(of) == (3 + 2 + 1, 3 + 2 + 1)
    assert view.height(view.tree(rich.quote("a", "b", "c", more=True)).nodes) == (1, 3)


# ── слой ─────────────────────────────────────────────────────────────────────

def test_a_layer_ends_with_its_way_out_and_has_no_bar():
    way = rich.row(CANCEL)
    assert layer(rich.para("a"), rich.row(rich.button("5", "x:5")), way) == []
    assert layer(rich.para("a"), rich.row(rich.button(chat_words.CLOSE, "x:c"))) == []
    for blocks in ((rich.para("a"),), (way, rich.para("a")), (rich.row(CANCEL, rich.button("5", "x:5")),)):
        assert any("не кончается" in p for p in layer(*blocks))
    assert any("панель под слоем" in p for p in layer(way, markup=BAR))


def test_the_prompt_of_the_join_message_ends_with_the_cancel_of_the_join():
    """Именно отменой подключения: «да» вопроса об отмене замены последней по-прежнему не стоит."""
    assert layer(rich.para("a"), rich.row(rich.button("Отменить", "gwj:cancel:1:a"))) == []
    assert any("не кончается" in p for p in layer(rich.para("a"), rich.row(rich.button("Отменить", "gwj:cancel_yes:1:a"))))


def test_a_layer_is_eight_blocks_at_most():
    assert layer(rich.para("a") * (view.LAYER_MAX - 1), rich.row(CANCEL)) == []
    assert any("слой из 9" in p for p in layer(rich.para("a") * view.LAYER_MAX, rich.row(CANCEL)))


def test_red_in_a_question_stands_right_before_the_way_out():
    red = rich.button("🗑 Удалить", "x:y", "danger")
    assert layer(rich.row(red), rich.row(CANCEL)) == [], "ряд, который телефон не вместил, переносится"
    assert any("красная в вопросе" in p for p in layer(rich.row(red, rich.button("5", "x:5"), CANCEL)))


def test_the_host_under_a_layer_is_judged_as_a_place():
    call = Call("= edit #1", rich.layered(rich.para("a"), rich.row(CANCEL)))
    assert any("не с пути" in p for p in view.page_problems(call))
    assert any("черт" in p for p in view.page_problems(Call("= edit #1", rich.layered(PATH, rich.row(CANCEL)) + rich.HR + rich.row(CANCEL))))


# ── слова ────────────────────────────────────────────────────────────────────

def test_a_date_is_drawn_by_telegram_for_the_one_whose_zone_is_unknown():
    for text in ("до 15.09", "до 15.09.27", "в 9:05", "в 18:00"):
        assert any("дата текстом" in p for p in place(rich.facts([("a", text)])))
        assert place(rich.facts([("a", text)]), viewer=False) == []
    assert place(rich.para("до " + WHEN), rich.para("1.25.3 · 192.0.2.10 · 3,5"), rich.para("<code>9:05</code>")) == []


def test_a_zone_label_is_refused_and_an_exception_is_counted():
    used: set[str] = set()
    assert any("метка пояса" in p for p in place(rich.para("в 18:00 (UTC+5)"), viewer=False))
    assert place(rich.para("Пояс: (UTC+5)"), viewer=False, times={"Пояс"}, used=used) == [] and used == {"Пояс"}


def test_a_link_to_an_own_screen_is_a_door_but_an_invitation_is_a_link():
    def of(payload: str) -> list[str]:
        return bare(rich.para(f'<a href="https://t.me/test_bot?start={payload}">a</a>'))
    assert any("ссылка на свой экран" in p for p in of("sub")) and any("свой экран" in p for p in of("dev-3-n"))
    assert of("AbCdEf12") == []


def test_a_toast_over_a_page_is_two_lines_unless_it_is_a_window():
    page = Call("= edit #1", PATH, markup=BAR)
    long = "x" * (view.SAID_MAX + 1)
    assert view.said_problems([page, Call(f"~ {long}", toast=long)]) != []
    assert view.said_problems([page, Call(f"~! {long}", toast=long)]) == []
    assert view.said_problems([page, Call(f"~ {long[1:]}", toast=long[1:])]) == []
    assert view.said_problems([Call("= edit #1", "a"), Call(f"~ {long}", toast=long)]) == []


# ── вход стенда ──────────────────────────────────────────────────────────────

def test_the_record_check_sends_a_page_to_the_rules_of_a_page():
    def of(*calls: Call) -> list[str]:
        rec = Record(action="> press x", calls=list(calls))
        return checks.problems("cl.x", rec) + checks.page_problems("cl.x", rec, viewer=True, times=())[0]
    good = Call("= edit #1", PATH + rich.para("до " + WHEN), markup=BAR)
    assert of(good) == [] and checks.time_problems("cl.x", Record("", [good]), (), {"UTC+5"}) == ([], set())
    assert any("тег <div>" in p for p in of(Call("= edit #1", PATH + "<div>a</div>", markup=BAR)))
    assert any("незакрытые" in p for p in of(Call("= edit #1", PATH + "<p>a", markup=BAR)))
    assert any("вне 1…64" in p for p in of(Call("= edit #1", PATH, markup=ui.rows([(bar.HOME, "x" * 65)]))))
    assert of(Call("+ send #1 → чат админ", rich.para("в 18:00"))) == [], "пояс чужого чата запись не называет"
