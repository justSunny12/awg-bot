"""Устройство с пределом профилю-держателю не заводится.

Цена ошибки: держателю заводится своё устройство, и приглашение этого человека потом не активируется
(снятие держателя встречает `not_empty`).
"""
from __future__ import annotations

import pytest

from awgbot.proto.errors import ApiError


def test_a_limited_device_for_a_holder_profile_is_refused_and_nothing_is_made(w):
    p = w.user(700)
    holder = w.hand(w.dev(p), 700, 800)
    with w.as_(1), pytest.raises(ApiError) as e:
        w.people.device_limited(holder, "Friend")
    assert (e.value.name, e.value.data.get("why")) == ("failed", "holder")
    assert w.devices.of_profile(holder) == []
