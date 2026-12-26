"""Письма по сроку при лежащей почте: одна попытка за такт, с отступом, и ни одно письмо не потеряно.

Цена ошибки: каждую минуту такт шлёт все просроченные письма по очереди, каждое ждёт срока сети, журнал растёт
строкой на письмо, а долги действий ждут конца этого круга; или одно негодное письмо держит все остальные.
"""
from __future__ import annotations

import pytest

from .test_events_queue import World

pytestmark = pytest.mark.unit


@pytest.fixture
def w(tmp_path):
    world = World(tmp_path)
    yield world
    world.kernel.close()


class Mail:
    def __init__(self, bad=lambda text: True) -> None:
        self.bad, self.tried, self.sent = bad, [], []

    def alert(self, text: str, queued_at: str) -> bool:
        self.tried.append(text)
        if self.bad(text):
            return False
        self.sent.append(text)
        return True


def _late(w: World, mail: Mail, n: int = 3) -> None:
    w.q.mail_by(mail, text=lambda row: str(row.seq))
    for i in range(n):
        w.ev.emit("evt_health_alarm", "", {"n": i + 1})
    assert len(w.q.pending()) == n, "событий меньше, чем писем в опыте"
    w.clock.shift(minutes=20)


def test_a_dead_mail_gets_one_try_a_tick_and_ever_rarer(w):
    mail = Mail()
    _late(w, mail)
    assert w.q.escalate() == 0 and len(mail.tried) == 1
    for _ in range(30):
        w.clock.shift(minutes=1)
        w.q.escalate()
    assert len(mail.tried) < 25, "отступа нет: попытка каждым тактом"
    assert len(set(mail.tried)) == 3, "письмо, стоящее за неушедшим, не пробовали вовсе"


def test_when_the_mail_is_back_every_letter_goes_once(w):
    mail = Mail()
    _late(w, mail)
    for _ in range(10):
        w.q.escalate()
        w.clock.shift(minutes=1)
    mail.bad = lambda text: False
    for _ in range(20):
        w.clock.shift(minutes=1)
        w.q.escalate()
    assert len(mail.sent) == 3 and len(set(mail.sent)) == 3


def test_one_bad_letter_does_not_hold_the_rest(w):
    mail = Mail()
    _late(w, mail)
    first = str(w.q.pending()[0].seq)
    mail.bad = lambda text: text == first
    for _ in range(6):
        w.q.escalate()
        w.clock.shift(minutes=1)
    assert len(mail.sent) == 2 and first not in mail.sent
