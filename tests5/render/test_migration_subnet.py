"""Почему подсеть второго интерфейса не годится — словами: не частная, занята и чем, своей не нашлось.

Цена ошибки: человек, назвавший подсеть, видит отказ без причины или код вместо слов и не знает, какую выбрать.
"""
from __future__ import annotations

from typing import get_args

import pytest

from awgbot.agent.migration.model import TakenBy
from awgbot.render.migration import migration_generation_pending, subnet_refused

TAKEN = {
    "iface": {"name": "awg0", "slot": None},
    "link": {"name": "Phone", "slot": 2},
    "host": {"name": "eth0", "slot": None},
    "lan": {"name": "Phone", "slot": 2},
    "resolver": {"name": None, "slot": None},
    "space": {"name": None, "slot": None},
}
CASES = [{"why": "subnet", "subnet": "private"}, {"why": "subnet"},
         {"why": "subnet", "subnet": "taken", "by": "link", "name": "gwj", "slot": None},
         *({"why": "subnet", "subnet": "taken", "by": by, **rest} for by, rest in TAKEN.items())]


def test_every_kind_of_taken_has_a_case():
    assert set(TAKEN) == set(get_args(TakenBy))


def test_each_reason_reads_differently():
    said = [subnet_refused(d) for d in CASES]
    assert len(set(said)) == len(said)


@pytest.mark.parametrize("data", CASES)
def test_no_code_reaches_the_words(data):
    got = subnet_refused(data)
    words = got.replace("<code>awg0</code>", "").replace("<code>gwj</code>", "").replace("<code>eth0</code>", "")
    for code in ("private", "taken", "iface", "link", "host", "lan", "resolver", "space", "subnet"):
        assert code not in words.split()
    assert not got.endswith(".")


def test_a_public_subnet_names_the_private_ranges():
    got = subnet_refused({"why": "subnet", "subnet": "private"})
    assert all(r in got for r in ("10.", "172.16", "192.168", "/24"))


def test_the_taker_is_named():
    assert "<code>awg0</code>" in subnet_refused({"subnet": "taken", "by": "iface", "name": "awg0"})
    assert "«Phone»" in subnet_refused({"subnet": "taken", "by": "lan", "name": "Phone", "slot": 2})
    assert "<code>gwj</code>" in subnet_refused({"subnet": "taken", "by": "link", "name": "gwj", "slot": None})
    got = subnet_refused({"subnet": "taken", "by": "host", "name": "eth0"})
    assert "<code>eth0</code>" in got and "сервера" in got


def test_a_gateway_without_a_name_is_named_by_its_number():
    assert "шлюза 4" in subnet_refused({"subnet": "taken", "by": "lan", "name": "", "slot": 4})


def test_an_unknown_taker_still_says_taken_without_the_code():
    got = subnet_refused({"subnet": "taken", "by": "dummy"})
    assert got.startswith("Подсеть занята") and "dummy" not in got


def test_no_free_subnet_reads_as_the_event_reason():
    assert subnet_refused({"why": "subnet"}).lower() in migration_generation_pending("subnet").lower()


def test_a_name_is_escaped():
    assert "<b>" not in subnet_refused({"subnet": "taken", "by": "iface", "name": "<b>"})
