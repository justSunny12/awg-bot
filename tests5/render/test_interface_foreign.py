"""Тревоги о чужом пире: снятый за занятый адрес не назван «в карантине»; снятый с сотнями адресов — текстом в
пределах сообщения Telegram.

Цена ошибки: администратор ищет в карантине пир, которого там нет; тревога длиннее 4096 знаков отвергается Telegram
и не доходит вовсе.
"""
from __future__ import annotations

from datetime import timedelta, timezone

from awgbot.proto import events as ev
from awgbot.render import events
from awgbot.render.interface import (REMOVED_SHOWN, TXT_REMOVED_PEER, TXT_TAKEN_PEER, TXT_UNKNOWN_PEER, VALUE_CHARS,
                                     removed_addresses)

TZ = timezone(timedelta(hours=3))


def _shown(variant: str, fields: dict) -> str:
    tmpl = events.find(ev.evt_interface_foreign_peer_found, variant, "admin")
    assert tmpl is not None, variant
    return tmpl.marked(fields, TZ)


def test_a_taken_stranger_is_not_said_to_be_in_quarantine():
    taken = _shown("taken", {"address": "10.8.1.2", "device": {"id": 7, "name": "<phone>"}})
    quarantined = _shown("quarantined", {"address": "10.8.1.2"})
    assert quarantined == TXT_UNKNOWN_PEER.format(ip="10.8.1.2")
    assert taken == TXT_TAKEN_PEER.format(ip="10.8.1.2", device=events.ref("device", 7, "&lt;phone&gt;"))
    assert quarantined != taken
    assert "карантин" in quarantined and "карантин" not in taken
    assert taken.startswith("🚨") and not taken.endswith(".")
    assert "<code>10.8.1.2</code>" in taken and "&lt;phone&gt;" in taken


def _removed_tail(got: str, ips: str, iface: str = "awg0") -> str:
    before, after = TXT_REMOVED_PEER.format(ips=ips, more="DUMMY_TAIL", iface=iface).split("DUMMY_TAIL")
    assert got.startswith(before) and got.endswith(after)
    return got[len(before):len(got) - len(after)]


def test_a_removed_stranger_with_a_huge_field_fits_one_message():
    field = ", ".join(["&" * 200] * 300)
    got = _shown("removed", {"addresses": field, "iface": "awg0", "more": 0})
    assert len(got) <= 4096
    ips = ", ".join(["&amp;" * (VALUE_CHARS - 1) + "…"] * REMOVED_SHOWN)
    tail = _removed_tail(got, ips)
    assert tail.strip() != str(300 - REMOVED_SHOWN)
    assert tail.endswith(f" {300 - REMOVED_SHOWN}")


def test_the_release_count_adds_to_the_rest_of_the_field():
    shown, more = removed_addresses("192.0.2.1/32, 192.0.2.2/32", 40)
    assert (shown, more) == ("192.0.2.1/32, 192.0.2.2/32", 40)
    values = [f"198.51.100.{i}/32" for i in range(REMOVED_SHOWN + 3)]
    shown, more = removed_addresses(", ".join(values), 5)
    assert shown.split(", ") == values[:REMOVED_SHOWN] and more == 8
    shown, more = removed_addresses("y" * 500, 0)
    assert len(shown) == VALUE_CHARS and more == 0


def test_a_value_that_looks_like_a_count_is_shown_as_written():
    shown, more = removed_addresses("192.0.2.1/32, …+5", 0)
    assert (shown, more) == ("192.0.2.1/32, …+5", 0), "значение пира принято за число не вошедших"
    got = _shown("removed", {"addresses": "192.0.2.1/32, …+5", "iface": "awg0", "more": 2})
    assert "<code>192.0.2.1/32, …+5</code>" in got
    tail = _removed_tail(got, "192.0.2.1/32, …+5")
    assert tail.endswith(" 2") and "5" not in tail and "7" not in tail


def test_the_template_says_how_many_did_not_fit_from_the_field():
    got = _shown("removed", {"addresses": "192.0.2.1/32, 192.0.2.2/32", "iface": "awg0", "more": 40})
    tail = _removed_tail(got, "192.0.2.1/32, 192.0.2.2/32")
    assert tail.endswith(" 40") and tail.strip() != "40"
    bare = _shown("removed", {"addresses": "192.0.2.1/32", "iface": "awg0", "more": 0})
    assert _removed_tail(bare, "192.0.2.1/32") == ""
