"""Слова событий об адресах сторон пары (`render/reserve/pair.py`): новый адрес второй стороны
и «адрес этого сервера, похоже, сменился» — по правилам уведомлений, без цитат текста.

Цена ошибки: адрес не моноширинным — его не скопировать касанием в правку настроек; имя
сервера без экранирования — разметка Telegram ломается и сообщение не уходит; точка в
конце или заголовок с точкой — вразрез со всеми уведомлениями бота; ключ настроек
словами — администратор не найдёт, что править.
"""
from __future__ import annotations

from datetime import timedelta, timezone

import pytest

from awgbot.domain.notices import reserve as old_path
from awgbot.proto import events as ev
from awgbot.render import events as rev
from awgbot.render.reserve import pair

pytestmark = pytest.mark.unit

TZ = timezone(timedelta(hours=5))
NAMES = ("Beta", "A <b>&\"'")


@pytest.mark.parametrize("name", NAMES)
def test_the_new_address_of_the_other_side_is_one_line_with_the_address_in_code(name):
    text = pair.peer_address_changed(name, "203.0.113.7")
    assert "\n" not in text and not text.endswith(".")
    assert "<code>203.0.113.7</code>" in text
    assert "<b>" not in text
    assert ("&lt;b&gt;" in text) if "<b>" in name else (f"«{name}»" in text)


@pytest.mark.parametrize("name", NAMES)
def test_the_own_address_warning_is_a_title_and_lines_by_the_rules(name):
    text = pair.own_address_differs(name, "203.0.113.7", "198.51.100.4")
    head, *body = text.split("\n")
    assert body, "многострочное уведомление в одну строку"
    assert not head.endswith(".") and head.startswith("⚠️")
    assert all(line.endswith(".") for line in body[:-1]), "строка в середине без точки"
    assert not text.endswith(".")
    for code in ("<code>203.0.113.7</code>", "<code>198.51.100.4</code>", "<code>network.self_host</code>"):
        assert code in text, code
    assert "<b>" not in text


@pytest.mark.parametrize("name", NAMES)
def test_the_gateway_variant_follows_the_same_rules_and_names_the_gateway(name):
    text = pair.own_address_differs_gateway(name, "203.0.113.7", "198.51.100.4")
    head, *body = text.split("\n")
    assert head == pair.own_address_differs("Beta", "203.0.113.7", "198.51.100.4").split("\n")[0], "заголовок вариантов разный"
    assert body and all(line.endswith(".") for line in body[:-1]) and not text.endswith(".")
    for code in ("<code>203.0.113.7</code>", "<code>198.51.100.4</code>", "<code>network.self_host</code>"):
        assert code in text, code
    assert "<b>" not in text
    assert ("&lt;b&gt;" in text) if "<b>" in name else (f"«{name}»" in text)


def test_the_templates_give_the_words_of_the_functions():
    shown = rev.registered()
    got = shown[(ev.evt_reservePair_peer_address_changed, "", "admin")].marked(
        {"peer": "Beta", "addr": "203.0.113.7"}, TZ)
    assert got == pair.peer_address_changed("Beta", "203.0.113.7")
    got = shown[(ev.evt_reservePair_own_address_differs, "pair", "admin")].marked(
        {"peer": "Beta", "seen": "203.0.113.7", "own": "198.51.100.4"}, TZ)
    assert got == pair.own_address_differs("Beta", "203.0.113.7", "198.51.100.4")
    got = shown[(ev.evt_reservePair_own_address_differs, "gateway", "admin")].marked(
        {"gateway": {"id": 2, "name": "Север"}, "seen": "203.0.113.7", "own": "198.51.100.4"}, TZ)
    assert got == pair.own_address_differs_gateway("Север", "203.0.113.7", "198.51.100.4")


def test_the_words_are_on_the_old_path_too():
    assert old_path.peer_address_changed is pair.peer_address_changed
    assert old_path.own_address_differs is pair.own_address_differs
    assert old_path.own_address_differs_gateway is pair.own_address_differs_gateway
