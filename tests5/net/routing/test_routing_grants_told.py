"""Слово о разрешении доступа через шлюзы — итогом, примерно через минуту после последнего касания.

Администратор щёлкает список «кому доступен»: разрешение действует сразу, а человеку уходит одно сообщение по
итоговому состоянию; ничего не изменилось — ничего. Слово держит агент (запись в базе), такт просыпается к сроку.

Цена ошибки: щелчок туда и обратно присылает человеку «добавлен» и тут же «больше не входит»; серия щелчков — их
череду; перезапуск агента теряет слово или говорит его дважды; уходящий профиль оставляет запись, которая держит
такт; держатель, получивший устройство за эту минуту, о доступе не узнаёт; отказ выдачи оставляет слово о том,
чего не случилось.
"""
from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from awgbot.agent.routing.access.told import JOB, QUIET_S

from ._make import ref

GRANTED, REVOKED = "evt_regionalRouting_access_granted", "evt_regionalRouting_access_revoked"


def _put(w, allowed, *profiles):
    with w.as_(1):
        return w.rt.grants_put(list(profiles), allowed)


def _words(w):
    return [e for e in w.events("routing").emitted if e.kind in (GRANTED, REVOKED)]


def _due(w, seconds=QUIET_S):
    return w.clock.now() + timedelta(seconds=seconds)


def _at(moment):
    return None if moment is None else datetime.fromisoformat(str(moment))


def test_a_grant_wakes_the_tick_which_asks_to_run_at_the_deadline_and_says_nothing_before(w):
    w.admin(1)
    p = w.user(700)
    due = _due(w)
    w.allow(p)
    assert JOB in w.sched("routing").woken(), "выдача не разбудила такт слова"
    assert _at(w.tick(JOB)) == due, "такт не попросил проснуться к сроку"
    w.clock.shift(seconds=QUIET_S - 1)
    assert _at(w.tick(JOB)) == due
    assert _words(w) == [], "слово сказано до срока"


def test_a_grant_is_said_once_at_the_deadline_with_the_old_fields(w):
    w.admin(1)
    p = w.user(700)
    b = w.dev(p, "B", as_=700)
    w.hand(b, 700, 800)
    w.allow(p)
    w.clock.shift(seconds=QUIET_S)
    assert w.tick(JOB) is None, "после слова такт ещё чего-то ждёт"
    got = _words(w)
    assert [e.kind for e in got] == [GRANTED] and got[0].fields["profile"] == ref(p, "Ann")
    assert {t.role for t in got[0].to} == {"user", "holder"}, f"не тем сказано: {got[0].to}"
    w.clock.shift(seconds=QUIET_S)
    w.tick(JOB)
    assert len(_words(w)) == 1, "слово сказано второй раз"


def test_there_and_back_within_a_minute_says_nothing(w):
    w.admin(1)
    p = w.user(700)
    w.allow(p)
    w.clock.shift(seconds=20)
    assert _put(w, False, p).profiles == [p], "отзыв не применён сразу"
    assert w.rt.grant(p).allowed is False
    w.clock.shift(seconds=QUIET_S)
    assert w.tick(JOB) is None
    assert _words(w) == [], "туда и обратно — а человеку сказано"


def test_a_series_ending_changed_says_one_word_of_the_end(w):
    w.admin(1)
    p = w.user(700)
    w.allow(p)
    _put(w, False, p)
    w.allow(p)
    w.clock.shift(seconds=QUIET_S)
    w.tick(JOB)
    assert [e.kind for e in _words(w)] == [GRANTED], "серия касаний — не одно слово итога"


def test_a_revoke_after_a_said_grant_is_said_by_itself(w):
    w.admin(1)
    p = w.user(700)
    w.allow(p)
    w.clock.shift(seconds=QUIET_S)
    w.tick(JOB)
    _put(w, False, p)
    w.clock.shift(seconds=QUIET_S)
    w.tick(JOB)
    assert [e.kind for e in _words(w)] == [GRANTED, REVOKED], "отзыв после сказанной выдачи не сказан"


def test_every_touch_moves_the_deadline(w):
    w.admin(1)
    p = w.user(700)
    w.allow(p)
    w.clock.shift(seconds=40)
    _put(w, False, p)
    w.clock.shift(seconds=10)
    due = _due(w)
    w.allow(p)
    w.clock.shift(seconds=QUIET_S - 10)                # первый срок прошёл, последний — нет
    assert _at(w.tick(JOB)) == due, "срок не сдвинулся последним касанием"
    assert _words(w) == []
    w.clock.shift(seconds=10)
    w.tick(JOB)
    assert [e.kind for e in _words(w)] == [GRANTED]


def test_each_profile_of_a_batch_and_of_a_later_touch_has_its_own_deadline(w):
    w.admin(1)
    p, q, s = w.user(700), w.user(800, "Bob"), w.user(900, "Eve")
    w.allow(p, q)
    w.clock.shift(seconds=30)
    later = _due(w)
    w.allow(s)
    w.clock.shift(seconds=QUIET_S - 30)
    assert _at(w.tick(JOB)) == later, "такт не попросил срок оставшегося профиля"
    assert sorted(e.fields["profile"]["id"] for e in _words(w)) == sorted([int(p), int(q)])
    w.clock.shift(seconds=30)
    assert w.tick(JOB) is None
    assert [e.fields["profile"]["id"] for e in _words(w)][-1] == int(s) and len(_words(w)) == 3


def test_a_restart_between_the_touch_and_the_deadline_neither_loses_nor_repeats_the_word(w):
    w.admin(1)
    p, q = w.user(700), w.user(800, "Bob")
    due = _due(w)
    w.allow(p)
    w.restart()
    assert _at(w.tick(JOB)) == due, "после перезапуска такт не знает срока"
    assert _words(w) == []
    w.clock.shift(seconds=QUIET_S)
    w.tick(JOB)
    assert [e.kind for e in _words(w)] == [GRANTED], "слово потеряно перезапуском"
    w.restart()
    w.tick(JOB)
    assert _words(w) == [], "после перезапуска слово сказано снова"
    w.allow(q)
    w.clock.shift(seconds=QUIET_S + 300)               # агент стоял, пока срок вышел
    w.restart()
    w.tick(JOB)                                        # ход на старте
    assert [e.fields["profile"]["id"] for e in _words(w)] == [int(q)], "просроченное на старте не доделано"


def test_a_leaving_profile_takes_its_word_away(w):
    w.admin(1)
    p = w.user(700)
    w.allow(p)
    w.clock.shift(seconds=QUIET_S)
    w.tick(JOB)
    _put(w, False, p)
    assert w.users.remove(p) is True
    assert w.tick(JOB) is None, "запись ушедшего профиля осталась ждать срока"
    w.clock.shift(seconds=QUIET_S)
    w.tick(JOB)
    assert [e.kind for e in _words(w)] == [GRANTED], "ушедшему профилю сказано"


def test_a_holder_who_got_a_device_within_the_minute_is_told(w):
    w.admin(1)
    p = w.user(700)
    d = w.dev(p, "Tab", as_=700)
    w.allow(p)
    w.clock.shift(seconds=20)
    w.hand(d, 700, 800)
    w.clock.shift(seconds=QUIET_S)
    w.tick(JOB)
    got = _words(w)
    assert len(got) == 1 and {t.role for t in got[0].to} == {"user", "holder"}, \
        "нынешнему держателю не сказано"


def test_a_failed_grant_leaves_no_word(w, monkeypatch):
    w.admin(1)
    p, q = w.user(700), w.user(800, "Bob")
    store = w.rt._core.store                           # отказ посреди транзакции выдачи — у второго профиля пачки
    real = store.grant_put

    def grant_put(profile, at):
        if int(profile) == int(q):
            raise RuntimeError("DUMMY")
        return real(profile, at)

    monkeypatch.setattr(store, "grant_put", grant_put)
    with pytest.raises(RuntimeError):
        w.allow(p, q)
    monkeypatch.undo()
    assert w.rt.grant(p).allowed is False, "отказ выдачи оставил разрешение"
    w.clock.shift(seconds=QUIET_S)
    assert w.tick(JOB) is None, "отказ выдачи оставил запись слова"
    assert _words(w) == []


def test_a_profile_without_an_account_gets_no_event_and_its_word_goes(w):
    w.admin(1)
    lone = w.users.create("Ivy", 0).id
    w.allow(lone)
    w.clock.shift(seconds=QUIET_S)
    assert w.tick(JOB) is None, "запись профиля без привязки осталась"
    assert _words(w) == []


def test_switching_the_whole_access_off_says_nothing_of_grants(make):
    w = make(settings={"app.routing.enabled": True})
    w.admin(1)
    p = w.user(700)
    w.allow(p)
    w.clock.shift(seconds=QUIET_S)
    w.tick(JOB)
    w.events("routing").clear()
    with w.as_(1):
        w.rt.enabled_put(False)
    assert JOB not in w.sched("routing").woken(), "выключатель доступа будит слово о разрешении"
    w.clock.shift(seconds=QUIET_S)
    assert w.tick(JOB) is None and _words(w) == []
