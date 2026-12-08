"""Вопрос о копии через шлюз в настоящей очереди событий ядра по каталогу поставки: ждёт один, свежий замещает
ждущий вместе со сроком; тот же файл после срока вопроса или после доставки — снова вопрос.

Цена ошибки: отложенная копия одна (новая вытесняет прежнюю), а вопросов ждёт несколько — кнопки прежнего
ведут к убранной копии; повторная присылка того же файла откладывает копию на час заново, а вопрос о ней
истекает по сроку первого — человек не может ответить на копию, которая лежит на диске.
"""
from __future__ import annotations

from typing import Any

import pytest

from awgbot.agent.kernel.events import Queue
from awgbot.agent.wire.gwchan import relay
from awgbot.agent.wire.gwchan.kinds import Message

from ._make import PHRASE, rider, slot

RELAYED = "evt_backup_copy_relayed"


@pytest.fixture
def q(b) -> Any:
    """Настоящая очередь ядра над базой стенда: выпуск модуля идёт и в журнал стенда, и в неё."""
    b.phrase(PHRASE)
    b.w.slots = [slot(1, name="North")]
    queue = Queue(b.st.kernel, clock=b.st.clock.clock, strict=True)
    log = b.events
    emit = type(log).emit.__get__(log)

    def teed(kind: str, variant: str = "", fields: Any = None, **kw: Any) -> tuple[int, ...]:
        emit(kind, variant, fields, **kw)
        return queue.emit(kind, variant, fields, **kw)
    log.emit = teed
    return queue


def send(b, data: bytes) -> None:
    r = rider(b)
    words: list = []
    for body in relay.split(data, "awg-bot-backup-main-20260115_120000.tgz.enc"):
        words.extend(r.word(1, Message("rst_part", body)))
    assert [w[1].get("ok") for w in words] == [True], "копия через шлюз не принята"


def copy_of(b) -> bytes:
    return b.copy_bytes(b.api.make().names[0])


def asked(q) -> list:
    return [r for r in q.pending() if r.kind == RELAYED]


def test_the_same_copy_sent_again_keeps_one_question_with_a_fresh_term(b, q):
    data = copy_of(b)
    send(b, data)
    first = asked(q)
    b.st.clock.shift(minutes=30)
    send(b, data)
    now = asked(q)
    assert len(first) == 1 and len(now) == 1, "о той же копии ждут два вопроса"
    assert now[0].fields["fp"] == first[0].fields["fp"]
    assert now[0].until > first[0].until, "вопрос о заново отложенной копии истекает по сроку первого"
    b.st.clock.shift(minutes=45)
    assert len(asked(q)) == 1, "вопрос истёк, а копия отложена на час заново"


def test_another_copy_replaces_the_waiting_question(b, q):
    send(b, copy_of(b))
    old = asked(q)[0].fields["fp"]
    b.st.clock.shift(minutes=2)
    send(b, copy_of(b))
    now = asked(q)
    assert len(now) == 1, "вопрос о вытесненной копии всё ещё ждёт"
    assert now[0].fields["fp"] != old and b.api.restore_ready(now[0].fields["fp"]).file is True


def test_the_same_copy_after_the_question_expired_is_asked_again(b, q):
    data = copy_of(b)
    send(b, data)
    b.st.clock.shift(minutes=61)
    assert asked(q) == [], "вопрос пережил свой срок"
    send(b, data)
    assert len(asked(q)) == 1, "после срока вопроса о той же копии не спрошено"


def test_the_same_copy_after_the_question_was_delivered_is_asked_again(b, q):
    data = copy_of(b)
    send(b, data)
    rows = asked(q)
    assert q.settle("telegram", [r.seq for r in rows], "delivered") == 1
    assert asked(q) == []
    b.st.clock.shift(minutes=2)
    send(b, data)
    assert len(asked(q)) == 1, "после доставленного вопроса о той же копии не спрошено снова"
