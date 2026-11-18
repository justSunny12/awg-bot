"""Ключи устройства не уходят в события, сигналы и отказы.

Цена ошибки: закрытый или общий ключ устройства попадает в очередь уведомлений, в журнал действий или в
данные отказа на провод — его видит бот и всё, что пишет журналы; с ним чужой поднимает туннель от имени
пользователя.
"""
from __future__ import annotations

import pytest

from awgbot.proto.errors import ApiError

from ._make import NEXT


def _keys(w, devices) -> set[str]:
    out: set[str] = set()
    for d in devices:
        s = w.devices.secret(d)
        out |= {k for k in (s.private_key, s.preshared_key) if k}
    return out


def _texts(w) -> str:
    parts: list[str] = []
    for name in w.names:
        log = w.events(name)
        parts += [repr(e) for e in log.emitted] + [repr(s) for s in log.signalled]
    return "\n".join(parts)


def test_no_private_or_preshared_key_lands_in_an_event_or_a_refusal(w):
    w.admin(1)
    w.wires.window()
    p = w.user(700, limit=1)
    q = w.user(701, "B", limit=1)
    d = w.dev(p)
    w.dev(q, "busy")                                      # у получателя нет места: перевод без места — отказ
    t = w.devices.twin_add(d, NEXT)
    w.hand(d, 700, 800)
    refusals: list[str] = []
    for fn in (lambda: w.devices.add(p, "x"), lambda: w.devices.handover(d), lambda: w.devices.move(d, q)):
        with w.as_(700):
            try:
                fn()
            except ApiError as e:
                refusals.append(repr(e.data))
    w.devices.gateway_put(d, True)
    with pytest.raises(ApiError) as e:
        w.devices.remove(d)
    refusals.append(repr(e.value.data))
    w.devices.gateway_put(d, False)
    keys = _keys(w, [d, t])
    with w.as_(1):
        w.devices.move(d, q, add_slot=True)
        keys |= _keys(w, [d])
        w.devices.remove(d)
    seen = _texts(w) + "\n".join(refusals)
    leaked = sorted(k for k in keys if k in seen)
    assert leaked == [], "ключ устройства попал в событие, сигнал или отказ"
    assert refusals, "сценарий не дал ни одного отказа — проверка пустая"
