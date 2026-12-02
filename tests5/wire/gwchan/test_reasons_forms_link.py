"""Причины отказов кодом (`gwchan/reasons.py`), формы полей (`gwchan/forms.py`), общие правила концов канала
(`gwchan/link.py`).

Цена ошибки: код более нового выпуска той же линии, ставший успехом или пропавший, — шлюз отказал, а сервер
показывает «применено»; текст системы без предела — строка провода за пределом; адреса сторон /30 у сервера и
шлюза разные — линк не поднимается; другой отпечаток фидов на одном из концов — шлюз отвергает каждую доставку и
качает фиды сам.
"""
from __future__ import annotations

import typing

import pytest

from awgbot.agent.wire.gwchan import forms, link, ownlists, reasons
from tests5.wire import _vectors as V


# ── причины ──────────────────────────────────────────────────────────────────

FAMILIES = typing.get_args(reasons.ReasonFamily)


def test_families_and_code_lists():
    assert set(FAMILIES) == {"cfg", "lists", "own", "svc", "rekey", "upd", "rst"}
    assert set(reasons.CODES) == set(FAMILIES)
    for fam, codes in reasons.CODES.items():
        assert reasons.UNKNOWN in codes, f"у семейства {fam} нет кода unknown"
        assert len(codes) == len(set(codes))
    assert set(reasons.REJECT_CODES) == {"not_domain", "server_host", "limit", "unknown"}
    assert "older" in reasons.CODES["upd"] and "line" in reasons.CODES["upd"]
    assert "downgrade" not in reasons.CODES["upd"] and "needs_main" not in reasons.CODES["upd"]
    assert "requires" not in reasons.CODES["upd"], "условия «нужен сервер новее» в 5.x нет"
    assert "rekey" in reasons.CODES["upd"] and "busy" in reasons.CODES["upd"]
    assert set(reasons.CODES["rst"]) >= {"big", "empty", "marks", "broken", "damaged"}, "коды relay.RelayWhy"


@pytest.mark.parametrize("fam,code", [(f, c) for f in reasons.CODES for c in reasons.CODES[f]])
def test_every_code_round_trips(fam, code):
    r = reasons.Reason(code, k="10.0.0.0/24", n=30, d="disk full")
    wire = reasons.pack_reason(fam, r)
    assert wire == {"c": code, "k": "10.0.0.0/24", "n": 30, "d": "disk full"}
    assert reasons.parse_reason(fam, wire) == r


def test_empty_parts_are_not_put_on_the_wire():
    assert reasons.pack_reason("cfg", reasons.Reason("busy")) == {"c": "busy"}
    assert reasons.parse_reason("cfg", {"c": "busy"}) == reasons.Reason("busy")


def test_pack_refuses_a_code_outside_the_family():
    with pytest.raises(ValueError):
        reasons.pack_reason("lists", reasons.Reason("bot_refused"))
    with pytest.raises(ValueError):
        reasons.pack_reason("upd", reasons.Reason("no_such_code"))


def test_an_unknown_code_from_a_later_release_is_unknown_with_what_came():
    got = reasons.parse_reason("cfg", {"c": "brand_new_code", "k": "env"})
    assert got.c == "unknown", "код более нового выпуска стал своим кодом или успехом"
    assert "brand_new_code" in got.d, "присланный код потерялся"
    assert len(got.d) <= reasons.SYS_TEXT_MAX


@pytest.mark.parametrize("raw", [None, "busy", 5, ["busy"], {"x": 1}])
def test_not_a_reason_is_unknown(raw):
    got = reasons.parse_reason("cfg", raw)
    assert got.c == "unknown"
    if not isinstance(raw, dict):
        assert got == reasons.Reason("unknown")


def test_system_text_and_key_are_limited():
    got = reasons.parse_reason("cfg", {"c": "write", "d": "x" * 1000, "k": "k" * 200})
    assert got.c == "write" and len(got.d) <= reasons.SYS_TEXT_MAX and len(got.k) <= reasons.K_MAX


# ── формы ────────────────────────────────────────────────────────────────────

def test_ranges():
    assert forms.SPACE_RANGES == ("10.0.0.0/8", "172.16.0.0/12")
    assert forms.PRIVATE_RANGES == ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")


@pytest.mark.parametrize("net,ok", [("10.200.0.0/24", True), ("172.16.0.0/12", True), ("172.31.255.0/24", True),
                                    ("10.0.0.0/8", True), ("192.168.1.0/24", False), ("172.32.0.0/24", False),
                                    ("8.8.8.0/24", False), ("10.0.0.0/7", False), ("garbage", False), ("", False)])
def test_in_space(net, ok):
    assert forms.in_space(net) is ok


def test_clean_str():
    assert forms.clean_str("abc") == "abc"
    assert forms.clean_str(5) == "" and forms.clean_str(None) == ""
    assert "\x00" not in forms.clean_str("a\x00b") and "\n" not in forms.clean_str("a\nb")
    assert len(forms.clean_str("x" * 2000)) == forms.STR_MAX
    assert forms.clean_str("x" * 50, 10) == "x" * 10


@pytest.mark.parametrize("form,value", [("int", 5), ("bool", False), ("ver", "5.0.0"), ("ver", "5.0.0.1"),
                                        ("hex16", "0123456789abcdef"), ("hex64", "ab" * 32), ("hex64_or_empty", ""),
                                        ("join_id", "0123456789abcdef"), ("slot", 1), ("slot", 64), ("tag", "v5.0.0"),
                                        ("tag_or_empty", ""), ("ask_what", "snap")])
def test_take_passes_good_values(form, value):
    assert forms.take(form, value) == value


@pytest.mark.parametrize("form,value", [("int", "5"), ("bool", 1), ("ver", "5.0"), ("ver", "v5.0.0"), ("slot", 0),
                                        ("slot", 65), ("hex16", "xyz"), ("join_id", "0123"), ("tag", "5.0.0"),
                                        ("ask_what", "all"), ("nonce", "AAEC"),
                                        ])
def test_take_refuses_values_not_of_the_form(form, value):
    with pytest.raises(forms.FormError) as e:
        forms.take(form, value)
    assert e.value.form == form


def test_nonce_form_is_16_bytes_base64url():
    assert forms.take("nonce", V.NONCE_B64) == V.NONCE_B64


# ── общие правила концов канала ──────────────────────────────────────────────

def test_default_port_and_bundle_keys():
    assert link.DEFAULT_PORT == 8787
    assert link.BUNDLE_KEYS == ("ADMIN_IPS", "LAN_SUBNETS", "LAN_MODE", "RESOLVER", "PEER_LAN_NETS")


def test_snap_field_names():
    from awgbot.agent.wire.gwchan import snapshot
    assert tuple(link.snap_field(k) for k in link.BUNDLE_KEYS) == snapshot.BUNDLE_FIELDS
    assert link.snap_field("ADMIN_IPS") == "admin_ips"


@pytest.mark.parametrize("cidr,want", [("10.99.0.0/30", ("10.99.0.1", "10.99.0.2")),
                                       ("10.99.0.4/30", ("10.99.0.5", "10.99.0.6")),
                                       ("10.99.0.0/29", ("", "")), ("10.99.0.0/31", ("", "")),
                                       ("garbage", ("", "")), ("", ("", "")),
                                       ("fd00::/126", ("", ""))])
def test_link_hosts(cidr, want):
    assert link.link_hosts(cidr) == want


def test_feeds_hash_is_the_42_print():
    assert link.feeds_hash("a.example.org\n", "198.51.100.0/24\n") == V.FEEDS_HASH, "разошёлся с util/gwlink 4.2.0"


def test_feeds_hash_separates_domains_and_nets():
    assert link.feeds_hash("a\n", "b\n") != link.feeds_hash("a\nb\n", "")
    assert len(link.feeds_hash("", "")) == 64


@pytest.mark.parametrize("raw,want", [("abc123", "abc123"), ("ABC", ""), ("aBc", "ac"), ("ab-cd", "abcd"), (5, "5"),
                                      (None, ""), ("f" * 100, "f" * 64)])
def test_clean_hex(raw, want):
    """Только знаки hex строчными (заглавные выброшены), не строка — её запись строкой, `None` — пусто."""
    assert link.clean_hex(raw) == want


def test_clean_hex_limit():
    assert link.clean_hex("a" * 40, limit=16) == "a" * 16


def test_ownlists_reject_codes_feed_the_reasons():
    assert typing.get_args(ownlists.RejectWhy) == reasons.REJECT_CODES
