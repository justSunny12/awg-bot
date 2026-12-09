"""Ждущие слова подписки, переставшие быть правдой: «истекла» после продления, «приостановлено» после снятия
приостановки — снимаются у всех адресатов, даже тех, кому слова «вернулся» не говорят.

Цена ошибки: администратор после продления без уведомления получает «подписка истекла»; держатель закрытого
другой причиной устройства после снятия приостановки получает «приостановлено».
"""
from __future__ import annotations

import pytest

from awgbot.proto import events_load

from ._make import subscribed

EXPIRED, EXTENDED, RESUMED = "evt_subscription_expired", "evt_subscription_extended", "evt_subscription_resumed"
PAUSED = "evt_subscription_paused"


def _threads(p, d, kind):
    own = events_load.thread_key(kind, "", {"profile": {"id": int(p)}})
    held = events_load.thread_key(kind, "", {"profile": {"id": int(p)}, "device": {"id": int(d)}})
    return own, held


@pytest.mark.parametrize("notify", [False, True])
def test_extend_takes_the_waiting_expiry_off_for_everyone(w, notify):
    p = subscribed(w, 700, "week")
    d = w.dev(p)
    w.hand(d, 700, 800)
    w.clock.shift(days=7, minutes=1)
    w.tick("subscription.expiry")
    log = w.events("subscription")
    roles = {t.role for e in log.of(EXPIRED) for t in e.to}
    assert {"user", "holder", "admin"} <= roles, roles
    log.clear()
    with w.as_(1):
        w.subscription.extend(p, "week", keep_remainder=False, notify=notify)
    own, held = _threads(p, d, EXPIRED)
    gone = [t for t, to in log.withdrawn if to is None]
    assert own in gone, "ждущее «истекла» владельца и администратора не снято"
    assert held in gone, "ждущее «истекла» держателя не снято"
    told = [t.role for e in log.of(EXTENDED) for t in e.to]
    assert ("user" in told) is notify, "«продлено» владельцу не по настройке"
    assert "admin" not in told


def test_leaving_a_pause_takes_off_the_holders_paused_word_even_without_resumed(w):
    p = subscribed(w, 700, "year")
    d = w.dev(p)
    w.hand(d, 700, 800)
    with w.as_(1):
        w.blocks.device_block(d, "admin_notified")
    with w.as_(700):
        w.subscription.pause(p, 3)
    log = w.events("subscription")
    assert log.of(PAUSED), "держателю не сказано «приостановлено»"
    log.clear()
    with w.as_(700):
        w.subscription.resume(p)
    _, held = _threads(p, d, PAUSED)
    assert held in [t for t, to in log.withdrawn if to is None], "«приостановлено» держателя не снято"
    assert not [e for e in log.of(RESUMED) if any(t.role == "holder" for t in e.to)], \
        "держателю закрытого устройства сказано «снова активен»"


def test_extend_takes_off_the_expiry_waiting_at_a_former_holder(w):
    """Ключ нити от держателя не зависит: устройство вернули владельцу — ждущее «истекла» бывшего держателя
    снимается продлением так же."""
    p = subscribed(w, 700, "week")
    d = w.dev(p)
    w.hand(d, 700, 800)
    w.clock.shift(days=7, minutes=1)
    w.tick("subscription.expiry")
    w.devices.rehome(d, p)
    assert w.devices.get(d).holder is None
    log = w.events("subscription")
    log.clear()
    with w.as_(1):
        w.subscription.extend(p, "week", keep_remainder=False, notify=False)
    _, held = _threads(p, d, EXPIRED)
    assert held in [t for t, to in log.withdrawn if to is None], "«истекла» бывшего держателя не снято"
