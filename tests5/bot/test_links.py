"""Какой экран открывает параметр `/start` (`awgbot/bot/links.py`): разборщики администратора и пользователя,
метка «-n» у ссылок из уведомлений (`mark_new`) и её снятие (`strip_new`).

Цена ошибки: ссылка из уведомления без метки перерисовывает живое меню где-то выше в чате — человек нажал,
«ничего не произошло»; метка на ссылке экрана открывает экран с экрана новым сообщением, и меню в чате
множатся; метка, приписанная коду приглашения, или код, обрезанный по «-n», — доступ по пересланной ссылке не
открывается; метка, вытолкнувшая параметр за 64 знака, — Telegram перестаёт считать текст ссылкой.
"""
from __future__ import annotations

import re

import pytest

from awgbot.bot import links
from awgbot.bot.keyboards.gateways import terms
from awgbot.render import links as grammar

BOT = "test_bot"


def _a(payload: str, label: str = "x", bot: str = BOT) -> str:
    return f'<a href="https://t.me/{bot}?start={payload}">{label}</a>'


def _payloads(text: str) -> list[str]:
    return re.findall(r'\?start=([A-Za-z0-9_-]+)"', text)


# ── каждая константа грамматики — свой экран ────────────────────────────────

@pytest.mark.parametrize("word, kind", [
    (grammar.ONLINE, "online"), (grammar.EXPIRING, "expiring"), (grammar.UNASSIGNED, "unassigned"),
    (grammar.UPD, "set_upd"), (grammar.TRAFFIC, "traffic"), (grammar.TRAFFIC_LOCAL, "traffic"),
    (grammar.MIGRATION, "migration"), (grammar.GATEWAYS, terms.LIST_KIND),
])
def test_each_admin_word_opens_its_screen(word, kind):
    assert links.parse_admin(word) == (kind, 0)


@pytest.mark.parametrize("head, kind", [
    # продление — слой над карточкой, своего вида нет: ссылка продления открывает карточку профиля
    (grammar.TRAFFIC, "traffic_dev"), (grammar.TRAFFIC_LOCAL, "traffic_dev"), (grammar.EXTEND, "cl"),
    (grammar.GW, "gw"), (grammar.CL, "cl"), (grammar.DEV, "dev"), (grammar.MIGRATION, "migration_cl"),
])
@pytest.mark.parametrize("t", [False, True])
def test_each_admin_head_opens_its_screen_with_the_id(head, kind, t):
    assert links.parse_admin(grammar.param(head, 42, t)) == (kind, 42)


@pytest.mark.parametrize("word, want", [(grammar.SUB, ("sub", 0)), (grammar.RF, ("rf", 0)),
                                        (grammar.param(grammar.DEV, 7), ("dev", 7))])
def test_each_client_parameter_opens_its_screen(word, want):
    assert links.parse_client(word) == want


@pytest.mark.parametrize("word, want", [(grammar.RF, ("rf", 0)), (grammar.param(grammar.DEV, 7), ("dev", 7)),
                                        (grammar.SUB, None), (grammar.ONLINE, None), ("CTEST0000001", None)])
def test_a_guest_has_the_links_of_a_user_but_the_subscription(word, want):
    assert links.parse_guest(word) == want


def test_refresh_is_not_a_screen_link():
    """«обновлено … 🔄» перерисовывает на месте: экраном не открывается и метку не получает."""
    assert links.parse_admin(grammar.REFRESH) is None and links.parse_client(grammar.REFRESH) is None
    assert not links.is_screen(grammar.REFRESH)


# ── разборщики — как в выпущенном боте, без резерва ─────────────────────────

@pytest.mark.parametrize("payload, want", [
    ("online", ("online", 0)), ("expiring", ("expiring", 0)), ("unassigned", ("unassigned", 0)),
    ("upd", ("set_upd", 0)), ("traffic", ("traffic", 0)), ("traffic_local", ("traffic", 0)),
    ("migration", ("migration", 0)),
    ("traffic-3", ("traffic_dev", 3)), ("traffic-3-t", ("traffic_dev", 3)), ("traffic_local-4-t", ("traffic_dev", 4)),
    ("traffic_local-4", ("traffic_dev", 4)),
    ("extend-4", ("cl", 4)), ("gw-2", ("gw", 2)), ("cl-5", ("cl", 5)), ("dev-7", ("dev", 7)),
    ("migration-3", ("migration_cl", 3)),
    ("cl-x", None), ("gw-", None), ("whatever", None), ("refresh", None), ("list-drift-2", ("gw_drift", 2)), ("sub", None),
    ("cl-", None), ("dev-5-x", None), ("Cabcdefghijk", None), ("", None), ("rsv", None), ("rsv-c9", None),
    ("online-1", None), ("extend", None),
])
def test_the_admin_grammar_is_what_it_was(payload, want):
    assert links.parse_admin(payload) == want


@pytest.mark.parametrize("payload, want", [
    ("sub", ("sub", 0)), ("rf", ("rf", 0)), ("dev-7", ("dev", 7)),
    ("dev-x", None), ("cl-5", None), ("online", None), ("CTEST0000001", None), ("dev-7-t", None),
    ("dev-", None), ("dev12", None), ("sub-1", None), ("F1a2b3c4d5e6", None), ("", None),
])
def test_the_client_grammar_is_what_it_was(payload, want):
    """Коды приглашений — 12 знаков без «-»: разбор ссылки их не трогает, они уходят в активацию как раньше."""
    assert links.parse_client(payload) == want


@pytest.mark.parametrize("payload", ["cl-²", "cl-²-n", "dev-²", "dev-٣-n", "traffic-²-t", "cl-99999999999999999999",
                                     "dev-99999999999999999999", "gw-0000000000"])
def test_unicode_digits_and_endless_numbers_are_not_links_and_do_not_raise(payload):
    """Цифра Юникода проходила str.isdigit и роняла int(); число без предела роняло запрос к базе."""
    assert links.parse_admin(payload.removesuffix("-n")) is None, payload
    assert links.parse_client(payload.removesuffix("-n")) is None, payload
    assert links.strip_new(payload) == (payload, False), payload
    assert not links.is_screen(payload)


@pytest.mark.parametrize("payload, admin, client", [
    ("cl-999999999", ("cl", 999999999), None), ("cl-1234567890", None, None),
    ("dev-999999999", ("dev", 999999999), ("dev", 999999999)), ("dev-1000000000", None, None),
    ("traffic-999999999-t", ("traffic_dev", 999999999), None), ("traffic-1000000000-t", None, None),
    ("gw-007", ("gw", 7), None), ("dev-0", ("dev", 0), ("dev", 0)),
])
def test_an_id_in_a_link_is_up_to_nine_ascii_digits(payload, admin, client):
    assert links.parse_admin(payload) == admin, payload
    assert links.parse_client(payload) == client, payload


# ── strip_new ───────────────────────────────────────────────────────────────

@pytest.mark.parametrize("payload, bare", [
    ("cl-5-n", "cl-5"), ("dev-7-n", "dev-7"), ("gw-2-n", "gw-2"), ("traffic-3-t-n", "traffic-3-t"),
    ("online-n", "online"), ("sub-n", "sub"), ("rf-n", "rf"), ("list-drift-2-n", "list-drift-2"),
])
def test_strip_new_takes_the_mark_off_a_screen_link(payload, bare):
    assert links.strip_new(payload) == (bare, True)


@pytest.mark.parametrize("payload", ["cl-5", "traffic-3-t", "online", "CTEST0000001", "", "refresh"])
def test_strip_new_leaves_unmarked_links_and_codes_as_they_are(payload):
    assert links.strip_new(payload) == (payload, False)


@pytest.mark.parametrize("code", ["FAbCdEfGh-n", "CTEST000-n", "Fdev-7-n", "whatever-n", "cl-5-n-n", "-n", "refresh-n",
                                  "rsv-n"])
def test_a_code_ending_in_the_mark_stays_whole(code):
    """Код, оканчивающийся на «-n», — не ссылка на экран: метку с него не снимаем, он уходит в проверку целиком."""
    assert links.strip_new(code) == (code, False)


@pytest.mark.parametrize("payload, want", [
    ("cl-5-n", ("cl", 5)), ("traffic-3-t-n", ("traffic_dev", 3)), ("gw-2-n", ("gw", 2)), ("online-n", ("online", 0)),
])
def test_the_admin_parser_reads_marked_links_after_strip(payload, want):
    bare, new = links.strip_new(payload)
    assert new and links.parse_admin(bare) == want, (bare, new)


@pytest.mark.parametrize("payload, want", [("dev-7-n", ("dev", 7)), ("sub-n", ("sub", 0)), ("rf-n", ("rf", 0))])
def test_the_client_parser_reads_marked_links_after_strip(payload, want):
    bare, new = links.strip_new(payload)
    assert new and links.parse_client(bare) == want, (bare, new)


# ── mark_new ────────────────────────────────────────────────────────────────

SCREENS = ["cl-5", "dev-7", "gw-2", "traffic-3-t", "traffic-3", "traffic_local-4-t", "online", "expiring",
           "unassigned", "upd", "traffic", "migration", "migration-3", "extend-4", "sub", "rf",
           "list-drift-2", "list-gwnets-2", "list-peernets", "list-snap-k3x9a2bq7d"]


@pytest.mark.parametrize("payload", SCREENS)
def test_every_screen_link_in_a_notification_gets_the_mark_once(payload):
    """Каждая ссылка на экран или список — с «-n» ровно один раз: повторный проход ничего не меняет."""
    text = f"🛰 {_a(payload, 'Beta')}: конфигурация неактуальна"
    once = links.mark_new(text)
    assert _payloads(once) == [payload + "-n"], once
    assert links.mark_new(once) == once


def test_several_links_in_one_notification_are_all_marked_and_the_text_around_is_untouched():
    text = (f"🛰 {_a('gw-1', 'Beta')}: конфигурация неактуальна\n"
            f" · …{_a('list-drift-1', 'и ещё 5')}\nпрофиль {_a('cl-3', 'Ann &amp; Co')}")
    got = links.mark_new(text)
    assert _payloads(got) == ["gw-1-n", "list-drift-1-n", "cl-3-n"], got
    assert re.sub(r"-n\"", '"', got) == text


@pytest.mark.parametrize("payload", ["CTEST0000001", "FAbCdEfGhIjK", "refresh", "whatever", "gwcfg-1",
                                     "list-", "list-gwnets-x", "cl-5-n-x", "rsv", "rsv-c9"])
def test_codes_refresh_and_foreign_payloads_are_not_marked(payload):
    text = f"ссылка: {_a(payload)}"
    assert links.mark_new(text) == text


def test_an_address_outside_href_is_not_touched():
    """Голый адрес текстом — не ссылка разметки: дописанная к нему метка сломала бы код в тексте."""
    text = "Открой https://t.me/test_bot?start=cl-5 или <code>t.me/test_bot?start=dev-7</code>"
    assert links.mark_new(text) == text


def test_links_without_start_and_to_another_site_are_not_touched():
    text = '<a href="https://t.me/beta_gw_bot">Beta</a> · <a href="https://example.org/?start=cl-5">x</a>'
    assert links.mark_new(text) == text


def test_a_link_to_another_bot_screen_is_marked_too():
    """Ссылка на экран — по грамматике параметра, имя бота любое (бот шлюза рисует ссылки своим именем)."""
    assert _payloads(links.mark_new(_a("gw-2", bot="beta_gw_bot"))) == ["gw-2-n"]


def test_the_mark_never_pushes_a_payload_past_64_characters():
    """Самый длинный параметр экрана с меткой — в 64 знаках; номер длиннее — не ссылка вовсе."""
    longest = grammar.param(grammar.TRAFFIC, 999_999_999, True)
    assert links.is_screen(longest) and len(longest) + len(links.NEW) <= 64, longest
    assert _payloads(links.mark_new(_a(longest))) == [longest + "-n"]
    edge = "cl-" + "1" * 61
    assert not links.is_screen(edge)
    assert links.mark_new(_a(edge)) == _a(edge)


@pytest.mark.parametrize("text", ["", "без ссылок", "start=cl-5"])
def test_texts_without_links_pass_as_they_are(text):
    assert links.mark_new(text) == text


def test_the_bot_name_is_the_one_the_port_knows():
    def port(username):
        return type("P", (), {"identity": lambda self: type("I", (), {"username": username})()})()
    assert links.bot_name(port(None)) == ""
    assert links.bot_name(port(BOT)) == BOT
