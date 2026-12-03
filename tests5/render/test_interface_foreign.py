"""Тревоги о чужом пире: снятый за занятый адрес не назван «в карантине»; снятый с сотнями адресов — текстом в
пределах сообщения Telegram.

Цена ошибки: администратор ищет в карантине пир, которого там нет; тревога длиннее 4096 знаков отвергается Telegram
и не доходит вовсе.
"""
from __future__ import annotations

from datetime import timedelta, timezone

from awgbot.proto import events as ev
from awgbot.render import events
from awgbot.render.interface import REMOVED_SHOWN, VALUE_CHARS, removed_addresses

TZ = timezone(timedelta(hours=3))


def _shown(variant: str, fields: dict) -> str:
    tmpl = events.find(ev.evt_interface_foreign_peer_found, variant, "admin")
    assert tmpl is not None, variant
    return tmpl.marked(fields, TZ)


def test_a_taken_stranger_is_not_said_to_be_in_quarantine():
    taken = _shown("taken", {"address": "10.8.1.2", "device": {"id": 7, "name": "<phone>"}})
    quarantined = _shown("quarantined", {"address": "10.8.1.2"})
    assert "карантин" in quarantined and "карантин" not in taken
    assert taken.startswith("🚨") and not taken.endswith(".")
    assert "<code>10.8.1.2</code>" in taken and "&lt;phone&gt;" in taken


def test_a_removed_stranger_with_a_huge_field_fits_one_message():
    field = ", ".join(["&" * 200] * 300)
    got = _shown("removed", {"addresses": field, "iface": "awg0"})
    assert len(got) <= 4096
    assert f"и ещё {300 - REMOVED_SHOWN}" in got


def test_the_release_mark_counts_into_the_rest():
    shown, more = removed_addresses("192.0.2.1/32, 192.0.2.2/32, …+40")
    assert (shown, more) == ("192.0.2.1/32, 192.0.2.2/32", 40)
    values = [f"198.51.100.{i}/32" for i in range(REMOVED_SHOWN + 3)]
    shown, more = removed_addresses(", ".join(values + ["…+5"]))
    assert shown.split(", ") == values[:REMOVED_SHOWN] and more == 8
    assert removed_addresses("…+5") == ("…+5", 0), "единственное значение — не пометка"
    shown, more = removed_addresses("y" * 500)
    assert len(shown) == VALUE_CHARS and more == 0
