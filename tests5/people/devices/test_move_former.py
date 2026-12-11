"""Перевод записи с прежнего основного — после переезда, пока стоит его строка, — отказ `failed{no_iface}` и без
перевыпуска ключей: служебная запись (карантин) и половина пары на прежнем человеку не отдаются.

Цена ошибки: человек получает устройство, которое погаснет вместе с прежним интерфейсом, и уборка снимает его запись
молча.
"""
from __future__ import annotations

import base64

import pytest

from ._make import MAIN
from .test_rekey_former import _Seen, _pair, _promote, _refused_untouched


def test_a_move_of_a_quarantined_record_on_the_former_main_refuses_no_iface_and_changes_nothing(w):
    c = w.user(702, "C")
    key = base64.b64encode(b"\xab" * 32).decode()
    q = w.devices.quarantine(key, key, "192.0.2.77", MAIN)
    assert q is not None
    _promote(w, 1)
    assert w.devices.get(q).iface == MAIN
    _refused_untouched(w, _Seen(w, [q]), lambda: w.devices.move(q, c))


@pytest.mark.parametrize("by", ["original", "twin"])
def test_a_move_without_rekey_of_a_pair_half_on_the_former_main_refuses_no_iface_and_changes_neither(w, by):
    c = w.user(702, "C")
    d, twin = _pair(w)
    seen = _Seen(w, [d, twin])
    assert seen.devices[d].holder is None
    target = d if by == "original" else twin
    _refused_untouched(w, seen, lambda: w.devices.move(target, c))
