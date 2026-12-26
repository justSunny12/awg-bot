"""Приостановка администратора под тихой блокировкой не уходит владельцу и держателю чтениями подписки;
внутри модуля причины читаются без среза.

Цена ошибки: вид приостановки выдаёт тихую блокировку на главной пользователя или держателя; своя пауза
владельца или приостановка при блокировке с уведомлением пропадает с их экранов; администратор теряет вид
приостановки; держателю уходит «доступ вернулся», когда устройство закрыто тихой блокировкой.
"""
from __future__ import annotations

import pathlib
import re

import pytest

import awgbot.agent
from awgbot.agent.subscription.model import NOT_PAUSED
from awgbot.proto.errors import ApiError
from ._make import subscribed

RESUMED = "evt_subscription_resumed"


def _closed(w, reason="admin_silent", days=5):
    p = subscribed(w, 700, "year")
    d = w.dev(p)
    w.hand(d, 700, 800)
    w.blocks.profile_block(p, reason)
    w.subscription.pause_admin(p, days)
    return p, d


def test_the_owner_does_not_get_the_admin_pause_under_a_silent_block(w):
    p, _ = _closed(w)
    with w.as_(700):
        got = w.subscription.get(p)
    assert got.pause is None and got.end == got.end_shown
    with w.as_(1):
        assert w.subscription.get(p).pause.mode == "admin_fixed"


@pytest.mark.parametrize("days", [5, 0])
def test_lifting_the_hidden_pause_is_refused_as_no_pause_and_keeps_it(w, days):
    p, _ = _closed(w, days=days)
    with w.as_(700), pytest.raises(ApiError) as e:
        w.subscription.resume(p)
    assert (e.value.name, e.value.data["why"]) == ("failed", NOT_PAUSED), "отказ выдал владельцу скрытую приостановку"
    with w.as_(1):
        assert w.subscription.get(p).pause.mode == ("admin_fixed" if days else "admin_open")


def test_the_holder_does_not_get_it_and_sees_the_real_end(w):
    p, _ = _closed(w, days=0)
    with w.as_(1):
        real_end = w.subscription.get(p).end_shown
        assert w.subscription.owner_terms(p).pause == "admin_open"
    with w.as_(800):
        terms = w.subscription.owner_terms(p)
    assert terms.pause is None and terms.end == real_end and real_end is not None


def test_with_a_notified_block_the_pause_is_seen(w):
    p, _ = _closed(w, "admin_notified")
    with w.as_(700):
        assert w.subscription.get(p).pause.mode == "admin_fixed"
    with w.as_(800):
        assert w.subscription.owner_terms(p).pause == "admin_fixed"


def test_the_own_pause_under_a_silent_block_is_seen(w):
    p = subscribed(w, 700, "year")
    with w.as_(700):
        w.subscription.pause(p, 3)
    w.blocks.profile_block(p, "admin_silent")
    with w.as_(700):
        assert w.subscription.get(p).pause.mode == "user"


def test_the_holder_is_not_told_the_access_is_back_under_a_silent_block_of_the_device(w):
    p = subscribed(w, 700, "year")
    d = w.dev(p)
    w.hand(d, 700, 800)
    w.blocks.device_block(d, "admin_silent")
    with w.as_(700):
        w.subscription.pause(p, 3)
        w.subscription.resume(p)
    assert w.events("subscription").of(RESUMED) == []


def test_public_reads_of_reasons_inside_the_agent_are_only_the_view_of_the_subscription():
    root = pathlib.Path(awgbot.agent.__file__).parent
    pattern = re.compile(r"blocks\.(profile|device|devices|profiles)\(")
    found = [str(f.relative_to(root)) for part in ("subscription", "people") for f in sorted((root / part).rglob("*.py"))
             if pattern.search(f.read_text(encoding="utf-8"))]
    assert found == [], "решение по причинам — по срезанному показу"


def test_both_manual_reasons_show_the_admin_pause(w):
    p, _ = _closed(w)
    w.blocks.profile_block(p, "admin_notified")
    with w.as_(700):
        assert w.subscription.get(p).pause.mode == "admin_fixed"
    with w.as_(800):
        assert w.subscription.owner_terms(p).pause == "admin_fixed"


def test_the_rights_are_asked_only_under_an_admin_pause_and_once(w, monkeypatch):
    p, _ = _closed(w)
    q = subscribed(w, 701, "year")
    asked: list[int] = []
    real = type(w.access).whoami
    monkeypatch.setattr(type(w.access), "whoami", lambda self: asked.append(1) or real(self))
    with w.as_(701):
        w.subscription.get(q)
        w.subscription.owner_terms(q)
    assert asked == [], "модуль прав спрошен без приостановки администратора"
    with w.as_(700):
        assert w.subscription.get(p).pause is None
        assert w.subscription.owner_terms(p).pause is None
    assert len(asked) == 2, "модуль прав спрошен дважды за чтение"


def test_a_hidden_fixed_pause_does_not_move_the_end_and_the_rest(w):
    """Срок, выросший в день тихой блокировки, выдал бы её: владельцу и держателю — конец до приостановки."""
    p = subscribed(w, 700, "year")
    d = w.dev(p)
    w.hand(d, 700, 800)
    with w.as_(700):
        before = w.subscription.get(p)
    w.blocks.profile_block(p, "admin_silent")
    w.subscription.pause_admin(p, 5)
    with w.as_(700):
        got = w.subscription.get(p)
    assert (got.end, got.end_shown, got.left_s) == (before.end, before.end_shown, before.left_s)
    with w.as_(800):
        assert w.subscription.owner_terms(p).end == before.end
    with w.as_(1):
        assert w.subscription.get(p).end != before.end, "администратору — записанный, сдвинутый конец"
