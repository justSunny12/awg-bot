"""Описатель идентичности между хостами (`agent/wire/ident.py`): строгий разбор кодом, отпечаток над составом.

Цена ошибки: описатель с лишним полем или чужим поставщиком, принятый молча, — шлюз или второй сервер
считает администратором не того; отпечаток, зависящий от имени или порядка, — сервер видит «разошлось» и
шлёт раздел `admin` заново на каждом такте, а подменённое второй стороной имя меняет отпечаток.
"""
from __future__ import annotations

import pytest

from awgbot.agent.wire import ident

A = {"p": "telegram", "s": "100000001", "h": "admin_one"}
B = {"p": "telegram", "s": "100000002"}


def test_constants():
    assert (ident.PROVIDER, ident.MAX, ident.PRINT_LEN, ident.SUBJECT_MAX, ident.HANDLE_MAX) == \
        ("telegram", 4, 16, 20, 32)


def test_a_good_descriptor_comes_back_in_order():
    assert ident.check_descriptor([A, B]) == [A, B]
    assert ident.check_descriptor([B, A]) == [B, A], "порядок важен: первая привязка — основная"
    assert ident.check_descriptor([]) == [], "пустой — без привязок"


def test_subjects_in_order():
    assert ident.subjects([A, B]) == ["100000001", "100000002"]
    assert ident.subjects([]) == []


@pytest.mark.parametrize("raw,why", [
    ("x", "not_list"), ({"p": "telegram"}, "not_list"), (None, "not_list"),
    ([A, B, {"p": "telegram", "s": "3"}, {"p": "telegram", "s": "4"}, {"p": "telegram", "s": "5"}], "too_many"),
    (["x"], "not_dict"), ([["telegram", "1"]], "not_dict"),
    ([{"p": "telegram", "s": "1", "x": "y"}], "extra_key"),
    ([{"p": "email", "s": "1"}], "provider"), ([{"s": "1"}], "provider"),
    ([{"p": "telegram", "s": "0123"}], "subject"), ([{"p": "telegram", "s": "abc"}], "subject"),
    ([{"p": "telegram", "s": 1}], "subject"), ([{"p": "telegram", "s": "1" * 21}], "subject"),
    ([{"p": "telegram"}], "subject"), ([{"p": "telegram", "s": ""}], "subject"),
    ([{"p": "telegram", "s": "1", "h": "@admin"}], "handle"), ([{"p": "telegram", "s": "1", "h": "a" * 33}], "handle"),
    ([{"p": "telegram", "s": "1", "h": ""}], "handle"), ([{"p": "telegram", "s": "1", "h": "имя"}], "handle"),
    ([{"p": "telegram", "s": "1"}, {"p": "telegram", "s": "1", "h": "x"}], "duplicate"),
])
def test_every_violation_refuses_the_whole_descriptor_by_code(raw, why):
    with pytest.raises(ident.IdWireError) as e:
        ident.check_descriptor(raw)
    assert e.value.why == why


@pytest.mark.parametrize("s", ["1", "9" * 20, "1234567890"])
def test_subject_bounds(s):
    assert ident.check_descriptor([{"p": "telegram", "s": s}]) == [{"p": "telegram", "s": s}]


def test_exactly_max_entries_pass():
    many = [{"p": "telegram", "s": str(i)} for i in range(1, ident.MAX + 1)]
    assert ident.check_descriptor(many) == many


def test_print_is_over_subjects_not_names_or_order():
    p = ident.descriptor_print([A, B])
    assert len(p) == ident.PRINT_LEN and all(c in "0123456789abcdef" for c in p)
    assert ident.descriptor_print([B, A]) == p, "отпечаток зависит от порядка"
    renamed = [dict(A, h="other_name"), B]
    assert ident.descriptor_print(renamed) == p, "отпечаток зависит от короткого имени"
    no_name = [{"p": "telegram", "s": A["s"]}, B]
    assert ident.descriptor_print(no_name) == p
    assert ident.descriptor_print([A]) != p, "отпечаток не видит состава"
    assert ident.descriptor_print([{"p": "telegram", "s": "100000003"}, B]) != p
    assert ident.descriptor_print([]) != p


def test_no_account_function_on_the_wire():
    """Номер аккаунта отдаёт `identity` полем привязки; прежней функции `account` в проводе нет."""
    assert not hasattr(ident, "account")
