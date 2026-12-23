"""Уведомление об истёкшей подписке людям: пользователю — что доступа нет и что продлевает администратор, держателю
переданного — о каждом устройстве, с именем владельца текстом.

Цена ошибки: пользователь ищет в боте, где оплатить, и пишет «где продлить?»; держатель получает ссылку на карточку
профиля, которая у него открывает лишь главную.
"""
from __future__ import annotations

from datetime import timedelta, timezone

from awgbot.proto import events as ev
from awgbot.proto.events_load import catalog
from awgbot.render import events
from awgbot.render.profile import friend_blocked_text
from awgbot.render.subscription import TXT_EXPIRED_CLIENT
from awgbot.render.subscriptions.card import EXPIRED_HINT

TZ = timezone(timedelta(hours=5))
OWNER = {"id": 3, "name": "Вася <тест>"}
DEVICE = {"id": 7, "name": "Телефон Артёма"}


def _shown(role: str, fields: dict) -> str:
    known = set(catalog()[ev.evt_subscription_expired].resolved("").fields)
    assert set(fields) <= known, sorted(set(fields) - known)
    tmpl = events.find(ev.evt_subscription_expired, "", role)
    assert tmpl is not None, role
    return tmpl.marked(fields, TZ)


def test_the_user_hears_that_access_stopped_and_who_extends_it():
    got = _shown("user", {"profile": OWNER})
    assert got.splitlines() == [TXT_EXPIRED_CLIENT, EXPIRED_HINT]


def test_the_holder_hears_about_the_device_with_the_owner_named_as_text():
    got = _shown("holder", {"profile": OWNER, "device": DEVICE})
    assert got == friend_blocked_text(DEVICE["name"], "Вася &lt;тест&gt;")
    assert "data-ref" not in got and "<a" not in got
