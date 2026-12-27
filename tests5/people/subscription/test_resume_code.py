"""Код выхода из приостановки письмом — только выпуском: приостановка его не заводит.

Цена ошибки: приостановка заводит код, который никто не видит (выход письмом выключен) — такт почты читает
ящик ради кода, которого никто не пришлёт; выпуск при чужой или снятой приостановке даёт код, открывающий не
то; новый выпуск оставляет прежний код живым или сбивает эпизод приостановки.
"""
from __future__ import annotations

import sqlite3

import pytest

from awgbot.agent.subscription import _pause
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
    w.tick("subscription.mail_codes")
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


def _paused_with_a_letter(w, tg: int = 700):
    mail = mail_of(w)
    mail.enabled = True
    p = subscribed(w, tg, "year")
    with w.as_(tg):
        w.subscription.pause(p, 5)
        mail.letter(w.subscription.resume_code(p))
    return mail, p


def test_a_letter_the_lift_failed_on_is_tried_again_and_answered(w, monkeypatch):
    """Ящик отдаёт письмо один раз: временный отказ базы оставил бы человека закрытым и без слова."""
    mail, p = _paused_with_a_letter(w)
    with monkeypatch.context() as m:
        m.setattr(_pause, "by_code", lambda ctx, raw: (_ for _ in ()).throw(ApiError("busy", {"why": "lock"})))
        w.tick("subscription.mail_codes")
        w.tick("subscription.mail_codes")
    assert w.subscription.get(p).pause is not None and mail.api.calls_of("reply") == []
    before = len(mail.api.calls_of("unread_take"))
    w.tick("subscription.mail_codes")
    assert w.subscription.get(p).pause is None, "письмо с верным кодом пропало"
    assert len(mail.api.calls_of("reply")) == 1
    order = [op for op in mail.api.ops() if op in ("unread_take", "reply")]
    assert order[before] == "reply", "ответ — только на письмо последней выдачи: повтор — до чтения ящика"
    with w.as_(700):
        w.subscription.pause(p, 5)
        w.subscription.resume_code(p)
    tried: list[str] = []
    monkeypatch.setattr(_pause, "by_code", lambda ctx, raw: tried.append(raw))
    w.tick("subscription.mail_codes")
    assert tried == [], "исполненное письмо повторяется"


def test_a_failed_letter_is_forgotten_when_no_code_is_live(w, monkeypatch):
    mail, p = _paused_with_a_letter(w)
    tried: list[str] = []

    def refuse(ctx, raw):
        tried.append(raw)
        raise ApiError("busy", {"why": "lock"})
    monkeypatch.setattr(_pause, "by_code", refuse)
    w.tick("subscription.mail_codes")
    with w.as_(700):
        w.subscription.resume(p)
    w.tick("subscription.mail_codes")
    with w.as_(700):
        w.subscription.pause(p, 5)
        w.subscription.resume_code(p)
    w.tick("subscription.mail_codes")
    assert len(tried) == 1, "письмо прошлой приостановки пережило её"


def _pause_row(w, p) -> dict:
    con = sqlite3.connect(w.kernel.path)
    con.row_factory = sqlite3.Row
    try:
        return dict(con.execute("SELECT * FROM client_pause WHERE client_id = ?", (int(p),)).fetchone())
    finally:
        con.close()


def test_the_issue_writes_only_the_code_of_the_pause_row(w):
    p = subscribed(w, 700, "year")
    with w.as_(700):
        w.subscription.pause(p, 5)
    before = _pause_row(w, p)
    with w.as_(700):
        code = w.subscription.resume_code(p)
    after = _pause_row(w, p)
    assert after.pop("resume_code") == code
    before.pop("resume_code")
    assert after == before, "выпуск кода переписал эпизод или счёт приостановки"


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
