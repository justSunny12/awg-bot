"""Блоки богатого сообщения: разметка, которую Telegram разбирает как задумано, и запреты, о которых он молчит."""
from __future__ import annotations

from html.parser import HTMLParser

import pytest

from awgbot.render.textfmt import rich


class _Tree(HTMLParser):
    """Теги с атрибутами по порядку и видимый текст; незакрытый тег — ошибка."""

    def __init__(self, text: str) -> None:
        super().__init__()
        self.tags: list[tuple[str, dict[str, str | None]]] = []
        self.words, self._open = "", []
        self.feed(text)
        self.close()
        assert not self._open, self._open

    def handle_starttag(self, tag, attrs):
        self.tags.append((tag, dict(attrs)))
        if tag not in ("br", "hr"):
            self._open.append(tag)

    def handle_endtag(self, tag):
        assert self._open.pop() == tag

    def handle_data(self, data):
        self.words += data

    def one(self, tag):
        found = [a for t, a in self.tags if t == tag]
        assert len(found) == 1, (tag, self.tags)
        return found[0]


def test_table_keeps_the_first_cell_left_and_the_others_right():
    got = _Tree(rich.table([("a", "b", "c"), ("d", "", "f")]))
    assert [a for t, a in got.tags if t == "td"] == [{}, {"align": "right"}, {"align": "right"}] * 2
    assert got.words == "abcdf" and rich.table([]) == ""


def test_door_is_a_link_button_with_the_start_parameter():
    got = _Tree(rich.go("cl-7", "A & <B>"))
    assert got.one("tg-button") == {"type": "callback_data", "style": "link", "data": rich.GO + "cl-7"}
    assert got.words == "A & <B>"


def test_row_button_has_a_style_only_when_named():
    plain, red = (a for t, a in _Tree(rich.row(rich.button("a", "x"), rich.button("b", "y", "danger"))).tags if t == "tg-button")
    assert "style" not in plain
    assert red["style"] == "danger"


@pytest.mark.parametrize("data", ["", "a&b", "a<b", 'a"b', "a b", "x" * (rich.DATA_MAX + 1), "ж" * (rich.DATA_MAX // 2 + 1)])
def test_button_data_telegram_would_break_is_an_error(data):
    with pytest.raises(ValueError):
        rich.word("a", data)


def test_longest_button_data_passes():
    assert _Tree(rich.word("a", "x" * rich.DATA_MAX)).one("tg-button")["data"] == "x" * rich.DATA_MAX


@pytest.mark.parametrize("make", [rich.head, rich.para, rich.quote, rich.foot, rich.mark, rich.fold,
                                  lambda t: rich.word(t, "x"), lambda t: rich.facts([(t, "")]), lambda t: rich.facts([("", t)])])
def test_a_name_typed_in_two_lines_is_one_line_and_not_a_failure_of_the_screen(make):
    assert make("a\nb") == make("a b")


@pytest.mark.parametrize("make", [rich.para, rich.quote])
def test_lines_are_separated_by_a_break(make):
    got = _Tree(make("a", "b", "c"))
    assert [t for t, _ in got.tags].count("br") == 2
    assert got.words == "abc"


def test_facts_are_two_cells_a_row_with_the_value_on_the_right():
    got = _Tree(rich.facts([("a", "1"), (rich.NEST + "b", rich.mark("2"))]))
    assert [t for t, _ in got.tags] == ["table", "tr", "td", "td", "tr", "td", "td", "mark"]
    assert [a.get("align") for t, a in got.tags if t == "td"] == [None, "right"] * 2


def test_nothing_to_show_gives_no_block():
    assert rich.facts([]) == rich.row() == ""


def test_fold_is_closed_unless_asked():
    assert "open" not in _Tree(rich.fold("a", rich.para("b"))).one("details")
    assert "open" in _Tree(rich.fold("a", rich.para("b"), opened=True)).one("details")


@pytest.mark.parametrize("inside", [(), ("",), (rich.facts([]), rich.row()), ("<p></p>",), ("<table compact striped></table>",)])
@pytest.mark.parametrize("opened", [False, True])
def test_a_fold_with_nothing_inside_is_its_title_alone(inside, opened):
    """Пустой раскрываемый блок Telegram отвергает вместе со всем сообщением."""
    assert rich.fold("a · <b>0</b>", *inside, opened=opened) == rich.para("a · <b>0</b>")


def test_a_fold_emptied_with_its_only_button_is_its_title_alone():
    full = rich.fold("b", rich.para("c"), rich.row(rich.button("d", "x:d")))
    page = rich.fold("a · 0", rich.row(rich.button("➕ d", "x:d"))) + full
    assert rich.filled(rich.without(page, "➕ d")) == rich.para("a · 0") + full
    assert rich.without(page, "d") == rich.fold("a · 0", rich.row(rich.button("➕ d", "x:d"))) + rich.fold("b", rich.para("c"))
    assert rich.mute(page) == rich.para("a · 0") + rich.fold("b", rich.para("c"))


def test_fold_summary_takes_no_button():
    with pytest.raises(ValueError):
        rich.fold(rich.go("x", "a"), rich.para("b"))


def test_long_quote_is_expandable_on_request():
    assert "expandable" not in _Tree(rich.quote("a")).one("blockquote")
    assert "expandable" in _Tree(rich.quote("a", more=True)).one("blockquote")


# ── готовое тело ─────────────────────────────────────────────────────────────
@pytest.mark.parametrize("html", [rich.para("a"), rich.head("a"), rich.facts([("a", "b")]), rich.fold("a", "b"), rich.foot("a"),
                                  rich.row(rich.button("a", "x")), rich.HR + "a", "x " + rich.go("cl-3", "a")])
def test_every_block_makes_a_page(html):
    assert rich.is_page(html)


@pytest.mark.parametrize("html", ["", "a\nb", "<b>a</b> <i>b</i> <code>c</code>", '<a href="https://t.me/x">a</a>', "<pre>a</pre>",
                                  "<blockquote expandable>a</blockquote>", "<tg-spoiler>a</tg-spoiler>", "&lt;p&gt;a&lt;table&gt;"])
def test_a_plain_text_is_no_page(html):
    assert not rich.is_page(html) and not rich.pressable(html)


def test_pressable_is_about_buttons_in_the_text():
    assert not rich.pressable(rich.para("a")) and rich.pressable(rich.para(rich.go("cl-3", "a")))


def test_mute_leaves_the_words_and_takes_the_buttons_and_the_layer():
    body = rich.para("x " + rich.go("cl-3", "a & b"), rich.word("c", "x:c")) + rich.row(rich.button("d", "x:d"), rich.button("e", "x:e"))
    want = rich.para("x a &amp; b", "c")
    assert rich.mute(body) == want == rich.mute(want)
    assert rich.mute(rich.layered(body, rich.quote("q"), rich.row(rich.button("f", "x:f")))) == want


def test_a_page_takes_one_layer():
    one = rich.layered(rich.para("a"), rich.quote("b"), rich.para("c"))
    assert one == rich.para("a") + rich.HR + rich.quote("b") + rich.para("c")
    with pytest.raises(ValueError):
        rich.layered(one, rich.para("d"))


def _folds(first: str, second: str, opened: str = "") -> str:
    return (rich.fold(first, rich.para(rich.word("a", "x:a")), opened="1" in opened)
            + rich.fold(second, rich.para(rich.word("b", "x:b")), opened="2" in opened))


def test_a_fold_is_known_by_the_lasting_part_of_its_summary():
    was, now = _folds("👥 A · 2 · 🟡 1", "📱 B"), _folds("👥 A · 3", "📱 B · 4")
    assert rich.reopened(now, was, "x:a") == _folds("👥 A · 3", "📱 B · 4", "1")
    assert rich.reopened(now, was, "x:b") == _folds("👥 A · 3", "📱 B · 4", "2")
    assert rich.reopened(now, was, "x:") == now, "данные сверяются целиком"
    assert rich.reopened(_folds("C", "D"), was, "x:a") == _folds("C", "D")


def test_a_press_in_the_layer_and_an_input_keep_what_was_open_under_it():
    layer = rich.row(rich.button("c", "x:c"))
    was = rich.layered(_folds("A", "B", "2"), layer)
    now = _folds("A", "B")
    assert rich.reopened(now, was, "x:c") == rich.reopened(now, was) == _folds("A", "B", "2")
    assert rich.reopened(now, was, "x:a") == _folds("A", "B", "1"), "нажали в хозяине — раскрыт тот, где нажали"
    assert rich.reopened(now, _folds("A", "B", "2")) == now, "слоя не было — не ввод"


def test_a_layer_stands_in_the_fold_it_was_called_from_and_stays_there():
    """Нажали в блоке — вопрос в нём же, последним, под чертой; шаги слоя и ввод текстом его не двигают; нажали вне
    блоков или блока больше нет — под всем экраном."""
    page, ask = _folds("A", "B") + rich.para("z"), (rich.quote("q"), rich.row(rich.button("n", "x:n")))
    laid = rich.reopened(rich.layered(page, *ask), page, "x:a")
    assert rich.split(laid) == (rich.reopened(page, page, "x:a"), "".join(ask), "A")
    assert laid.endswith("</details>" + rich.para("z")) and laid.count(rich.HR) == 1
    step = (rich.para("дальше"), rich.row(rich.button("m", "x:m")))
    for data in ("x:n", ""):
        assert rich.split(rich.reopened(rich.layered(page, *step), laid, data))[1:] == ("".join(step), "A"), data
    assert rich.reopened(page, laid, "x:n") == rich.reopened(page, page, "x:a"), "слой закрыт — блок раскрыт"
    assert rich.split(rich.reopened(rich.layered(page, *ask), laid, "x:b"))[2] == "B", "нажали в другом блоке"
    assert rich.reopened(rich.layered(page, *ask), page, "x:else") == rich.layered(page, *ask)
    assert rich.reopened(rich.layered(rich.para("z"), *ask), laid, "") == rich.layered(rich.para("z"), *ask)
    assert rich.mute(laid) == rich.mute(rich.reopened(page, page, "x:a"))


def test_a_layer_in_an_emptied_fold_has_no_line_above():
    """Кроме вопроса, в блоке ничего: черте отделять нечего. Дальше — как у прочих."""
    page = rich.fold("A · 0", rich.row(rich.button("➕", "x:a"))) + rich.para("z")
    host, ask = rich.without(page, "➕"), (rich.para("q"), rich.row(rich.button("n", "x:n")))
    laid = rich.reopened(rich.layered(host, *ask), page, "x:a")
    assert rich.HR not in laid and rich.filled(laid) == laid and rich.split(laid)[1:] == ("".join(ask), "A")
    assert rich.reopened(rich.layered(host, *ask), laid, "") == laid, "повтор ввода"
    assert rich.reopened(page, laid, "x:n") == rich.reopened(page, page, "x:a"), "отмена — блок раскрыт, кнопка на месте"
    assert rich.mute(laid) == rich.para("A · 0") + rich.para("z")


def test_a_fold_the_screen_opened_itself_stays_open():
    now = _folds("A", "B", "1")
    assert rich.reopened(now, _folds("A", "B"), "x:a") == now


# ── текст обычного сообщения блоками ─────────────────────────────────────────

@pytest.mark.parametrize(("said", "want"), [
    ("а\nб", "<p>а<br>б</p>"),
    ("а\n\n  б", "<p>а<br><br>\u00a0\u00a0б</p>"),
    ("<b>а\n<blockquote>ц\nц</blockquote>\nб</b> в", "<p><b>а</b></p><blockquote><b>ц<br>ц</b></blockquote><p><b>б</b> в</p>"),
    ("а\n<pre>к\n  д</pre>\nб", "<p>а</p><pre>к\n  д</pre><p>б</p>"),
    ('<pre><code class="language-python">к\nд</code></pre>', '<pre><code class="language-python">к\nд</code></pre>'),
    ('<tg-emoji emoji-id="1">👍</tg-emoji>', '<p><tg-emoji emoji-id="1">👍</tg-emoji></p>'),
    (" \n", ""), ("", "")],
    ids=["break", "indent", "quote-in-bold", "pre", "code", "emoji", "blank", "empty"])
def test_a_plain_message_becomes_blocks_of_the_same_look(said, want):
    assert rich.letter(said) == want


def test_a_kept_message_is_one_quote_without_paragraphs_inside():
    got = rich.letter_quote("а\n<blockquote>ц</blockquote>\nб &lt;")
    assert got == "<blockquote expandable>а<blockquote>ц</blockquote>б &lt;</blockquote>"
    assert _Tree(got).words == "ацб <"
