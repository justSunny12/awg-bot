"""Ссылка на конфигурацию в эталоне: тело `<code>vpn://…</code>` сравнивается маской с обеих сторон, всё прочее —
строго, число ссылок — тоже.

Цена ошибки: без маски выдача ссылки не сходится ни с одним эталоном (ключи стенда и 4.2.0 разные по построению);
маска шире тела прячет правку текста рядом со ссылкой или лишнюю ссылку в сообщении.
"""
from __future__ import annotations

import pytest

from tests5.bot.screens.kit import catalog

HEAD = "### cl.gen.link — ссылка\n> press m:gen_link\n+ send #2\n"
TAIL = "Открой AmneziaVPN\n  [⬅️ В меню | m:main]\n"


def block(*lines: str) -> str:
    return HEAD + "".join(f"{x}\n" for x in lines) + TAIL


def test_different_link_bodies_are_equal():
    assert catalog.same(block("🔗 Ссылка", "<code>vpn://RFVNTVktQ09ORklH</code>"),
                        block("🔗 Ссылка", "<code>vpn://AAAJSXjadVZtbts4EL2Kod-pG0p2</code>"))


@pytest.mark.parametrize("got", [
    block("🔗 Ссылка!", "<code>vpn://AAAJ</code>"),
    block("🔗 Ссылка", "<code>vpn://AAAJ</code> "),
    block("🔗 Ссылка", "<code>vpn://AAAJ</code> ещё"),
    block("🔗 Ссылка", "<b>vpn://AAAJ</b>"),
    block("🔗 Ссылка", "<code>vpn:/AAAJ</code>"),
    block("🔗 Ссылка", "<code>vpn://AAAJ</code>", "лишняя строка"),
], ids=["text-before", "space-after", "text-after", "other-tag", "other-scheme", "extra-line"])
def test_a_difference_outside_the_body_fails(got):
    assert not catalog.same(block("🔗 Ссылка", "<code>vpn://RFVNTVktQ09ORklH</code>"), got)


def test_an_empty_link_body_fails():
    assert not catalog.same(block("🔗 Ссылка", "<code>vpn://RFVNTVktQ09ORklH</code>"), block("🔗 Ссылка", "<code>vpn://</code>"))
    assert not catalog.same(block("🔗 Ссылка", "<code>vpn://</code>"), block("🔗 Ссылка", "<code>vpn://AAAJ</code>"))


def test_two_links_against_one_fail():
    one = block("<code>vpn://RFVNTVktQ09ORklH</code>")
    two = block("<code>vpn://AAAJ</code>", "<code>vpn://BBBB</code>")
    assert not catalog.same(one, two) and not catalog.same(two, one)
    assert not catalog.same(block("<code>vpn://A</code> <code>vpn://B</code>"), block("<code>vpn://A</code>"))


def test_the_mask_covers_the_body_only():
    assert catalog.masked("x <code>vpn://AAAJ</code> y\n<code>vpn://</code>") == \
        "x <code>vpn://…</code> y\n<code>vpn://</code>", "пустое тело маска не прячет"
    assert catalog.masked("<code>vpn://A\nB</code>") == "<code>vpn://A\nB</code>", "тело в одну строку"
