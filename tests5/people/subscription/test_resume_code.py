"""Код выхода из приостановки письмом — только выпуском: приостановка его не заводит.

Цена ошибки: приостановка заводит код, который никто не видит (выход письмом выключен) — такт почты читает
ящик ради кода, которого никто не пришлёт; выпуск при чужой или снятой приостановке даёт код, открывающий не
то; новый выпуск оставляет прежний код живым или сбивает эпизод приостановки.
"""
from __future__ import annotations

import pytest

from awgbot.proto.errors import ApiError

from ._make import mail_of, subscribed


def _why(e):
    return e.value.name, e.value.data.get("why")


def test_a_pause_without_the_issue_has_no_live_code_and_the_mailbox_is_not_read(w):
    mail = mail_of(w)
    mail.enabled = True
    p = subscribed(w, 700, "year")
    with w.as_(700):
        w.subscription.pause(p, 5)
    assert w.subscription.code_live() is False
    assert w.subscription.mail_codes() == 0
    assert mail.api.calls_of("unread_take") == [], "ящик читается без кода"


def test_a_new_code_kills_the_previous_one_and_keeps_the_episode(w):
    p = subscribed(w, 700, "year")
    with w.as_(700):
        w.subscription.pause(p, 5)
        before = w.subscription.get(p)
        old = w.subscription.resume_code(p)
        new = w.subscription.resume_code(p)
    assert old != new and w.subscription.code_live() is True
    assert w.subscription.get(p) == before, "выпуск кода сдвинул приостановку или счёт"
    assert w.subscription.resume_by_code(old) is None, "прежний код выхода принят"
    assert w.subscription.resume_by_code(new) is not None
    assert w.subscription.code_live() is False


@pytest.mark.parametrize("state", ["none", "admin", "lifted"])
def test_no_code_without_the_owner_pause(w, state):
    p = subscribed(w, 700, "year")
    if state == "admin":
        w.subscription.pause_admin(p, 5)
    elif state == "lifted":
        with w.as_(700):
            w.subscription.pause(p, 5)
            w.subscription.resume_code(p)
            w.subscription.resume(p)
    with w.as_(700), pytest.raises(ApiError) as e:
        w.subscription.resume_code(p)
    assert _why(e) == ("failed", "not_paused")
    assert w.subscription.code_live() is False


def test_the_code_survives_an_extension_during_the_pause(w):
    p = subscribed(w, 700, "year")
    with w.as_(700):
        w.subscription.pause(p, 5)
        code = w.subscription.resume_code(p)
    with w.as_(1):
        w.subscription.extend(p, "year", True)
    assert w.subscription.resume_by_code(code) is not None, "продление погасило код выхода"
