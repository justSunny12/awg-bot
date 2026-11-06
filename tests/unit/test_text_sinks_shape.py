"""Проверка формы там, где значение становится текстом для программы: таблица
транзита и таблица адресов локальных сетей (`nft -f`), белый список SSH
файервола, разбор ключей и адресов прежнего слоя AWG, поля документа
конфигурации шлюза.

Цена ошибки: имя линка `x"\\ninclude "/etc/shadow"\\n#` в тексте таблицы —
своя строка в операции nft, которую исполняет root (у гостя — его образ
строит не core, и кодека провода перед текстом нет); адрес со «зоной» IPv6
(`fe80::1%x}`) в белом списке SSH — таблица файервола, которую nft больше не
принимает, и файервол не перерисовывается, пока запись не удалят; шаблон с
`$` пропускает перевод строки в конце значения, `\\d` — цифры чужих
письменностей, и значение уходит строкой в конфиг.
"""
from __future__ import annotations

import dataclasses

import pytest

from awgbot.core.route.table import Image, render
from awgbot.domain.gwcfg import check as gwcheck
from awgbot.domain.gwcfg import doc as gwdoc
from awgbot.domain.gwcfg.doc import CfgError
from awgbot.infra import nftguard
from awgbot.infra.awg.common import AwgError, _validate_ip, _validate_key
from awgbot.infra.routing import RoutingError, lanmap

pytestmark = pytest.mark.unit

INJECT_LINK = 'x"\ninclude "/etc/shadow"\n#'
GOOD = Image().with_dst("vpn_u2").with_src("rt_src_u2", ["10.8.1.5"]).with_rules([("rt_src_u2", "vpn_u2")], 1)


# ── таблица транзита: образ, собранный в обход проверок ──────────────────────
@pytest.mark.parametrize("field, value", [
    ("clamps", (INJECT_LINK,)),
    ("clamps", ('awglink"; flush ruleset',)),
    ("dst", ('vpn_u2 { type ipv4_addr; }\nflush ruleset\nadd set inet awg_bot_route x',)),
    ("src", {'rt_src_u2"; flush ruleset; "': ("10.8.1.5",)}),
    ("rules", (("rt_src_u2", "vpn_u2\ninclude \"/etc/shadow\""),)),
], ids=["clamp-include", "clamp-flush", "dst", "src", "rule"])
def test_render_refuses_an_image_assembled_around_the_checks(field, value):
    """Образ, собранный мимо `with_*` (`dataclasses.replace`, как его может
    собрать путь гостя), с именем не по форме — `ValueError` у самого текста,
    а не строка правил с чужой командой."""
    bad = dataclasses.replace(GOOD, **{field: value})
    with pytest.raises(ValueError):
        render(bad)


def test_render_of_a_good_image_still_names_its_link():
    text = render(GOOD.with_clamp("awglink"))
    assert 'oifname "awglink"' in text and "include" not in text, text


# ── таблица адресов локальных сетей ──────────────────────────────────────────
@pytest.mark.parametrize("link", [INJECT_LINK, 'awglink"; flush ruleset', "awg link", "-awg", "a" * 16, ""])
def test_lanmap_refuses_a_link_name_out_of_shape(link):
    """Имя линка слота берётся из базы (у гостя — из реплики второй стороны):
    не по форме — `RoutingError`, таблица не собрана."""
    entries = [lanmap.Entry(1, link, "192.168.1.0/24", "10.240.1.0/24")]
    with pytest.raises(RoutingError):
        lanmap.render(entries, "10.240.0.0/12", {1: "10.240.0.0/16"})


def test_lanmap_with_good_links_still_renders():
    entries = [lanmap.Entry(1, "awglink", "192.168.1.0/24", "10.240.1.0/24"),
               lanmap.Entry(2, "awg.link-2_x", "192.168.2.0/24", "10.241.2.0/24")]
    text = lanmap.render(entries, "10.240.0.0/12", {1: "10.240.0.0/16", 2: "10.241.0.0/16"})
    assert '"awglink"' in text and '"awg.link-2_x"' in text


# ── белый список SSH файервола ───────────────────────────────────────────────
@pytest.mark.parametrize("entry", ["fe80::1%x}", "fe80::1%x}{", "fe80::1%eth0", "fe80::1%x\nflush ruleset",
                                   "fe80::/64%x"])
def test_classify_refuses_an_address_with_a_zone(entry):
    """Зона IPv6 (`%…`) допускает любые знаки, а `str()` их сохраняет: запись
    ушла бы в `elements = { … }` как есть."""
    with pytest.raises(ValueError):
        nftguard.classify(entry)


def test_classify_still_takes_plain_v6_and_v4():
    assert nftguard.classify("2001:db8::1") == ("6", "2001:db8::1/128")
    assert nftguard.classify("203.0.113.7") == ("4", "203.0.113.7/32")


# ── разбор прежнего слоя AWG ─────────────────────────────────────────────────
KEY = "A" * 43 + "="


@pytest.mark.parametrize("key", [KEY + "\n", KEY + "\nPostUp = id", "A" * 42 + "=="])
def test_a_key_with_a_trailing_line_break_is_refused(key):
    with pytest.raises(AwgError):
        _validate_key(key)


@pytest.mark.parametrize("ip", ["10.8.1.5\n", "10.8.1.5\nPostUp = id", "١٠.8.1.5", "10.8.1.٥", "10.8.1.256"])
def test_an_address_with_a_line_break_or_foreign_digits_is_refused(ip):
    with pytest.raises(AwgError):
        _validate_ip(ip)


def test_plain_key_and_address_still_pass():
    assert _validate_key(KEY) == KEY and _validate_ip("10.8.1.5") == "10.8.1.5"


# ── документ конфигурации шлюза ──────────────────────────────────────────────
TOKEN = "12345:" + "A" * 30


@pytest.mark.parametrize("value", ["١٢٣٤٥:" + "A" * 30, "12345:" + "A" * 19, "1234٥:" + "A" * 30])
def test_a_token_with_foreign_digits_is_refused(value):
    """Перевод строки в значении документ схлопывает раньше (`norm`); цифры
    других письменностей `\\d` пропускал."""
    with pytest.raises(CfgError):
        gwcheck.check_token({"value": value})


@pytest.mark.parametrize("name", ["srv\nx", "a" * 65, "srv one", "srv;x"])
def test_a_server_name_out_of_shape_is_refused(name):
    with pytest.raises(CfgError):
        gwcheck.check_server({"name": name})


def test_token_and_name_in_shape_still_pass():
    assert gwcheck.check_token({"value": TOKEN}) == {"value": TOKEN}
    assert gwcheck.check_server({"name": "vps-1.example"}) == {"name": "vps-1.example"}


MAIL = {"login": "a@b.c", "password": "p", "imap_host": "imap.example.org", "smtp_host": "smtp.example.org",
        "imap_port": 993, "smtp_port": 465}


@pytest.mark.parametrize("host", ["imap.example.org\n", "imap.example.org\nx"])
def test_a_mail_host_with_a_line_break_is_refused(host):
    with pytest.raises(CfgError):
        gwcheck.check_mail(dict(MAIL, imap_host=host))


@pytest.mark.parametrize("raw, want", [("abc123", "abc123"), ("abc123\n", ""), ("ABC", ""), ("ab\ncd", "")])
def test_hex_fields_of_the_document_take_only_lowercase_hex_without_a_line_break(raw, want):
    assert gwdoc._hex(raw) == want, raw
