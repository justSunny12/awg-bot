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
                                  lambda t: rich.word(t, "x"), lambda t: rich.facts([(t, "")]), lambda t: rich.facts([("", t)]),
                                  lambda t: rich.copy(t, "x"), lambda t: rich.copy("x", t)])
def test_newline_that_telegram_would_swallow_is_an_error(make):
    with pytest.raises(ValueError):
        make("a\nb")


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


def test_fold_summary_takes_no_button():
    with pytest.raises(ValueError):
        rich.fold(rich.go("x", "a"), rich.para("b"))


def test_long_quote_is_expandable_on_request():
    assert "expandable" not in _Tree(rich.quote("a")).one("blockquote")
    assert "expandable" in _Tree(rich.quote("a", more=True)).one("blockquote")


def test_copy_carries_the_value_whole():
    value = 'vpn://a&"b"<c>'
    got = _Tree(rich.copy("a", value)).one("tg-button")
    assert got == {"type": "copy_text", "text": value}


def test_copy_longer_than_telegram_takes_is_an_error():
    longest = "x" * rich.COPY_MAX
    assert _Tree(rich.copy("a", longest)).one("tg-button")["text"] == longest
    for value in ("", longest + "x"):
        with pytest.raises(ValueError):
            rich.copy("a", value)
