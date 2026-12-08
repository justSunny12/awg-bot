"""Очередь событий ядра: письмо (занятие, итоговая отметка, отметка прежней жизни процесса, повтор
тревоги), суточная уборка пачками, замок записи выпуска и номер повода ожидания.

Цена ошибки: письмо из транзакции модуля запирает базу на время отправки; процесс, остановленный посреди
отправки, оставляет тревогу помеченной ушедшей навсегда; повтор тревоги наследует письмо, которое не ушло;
очередь растёт без края; событие «один раз» уходит дважды; событие, выпущенное между чтением очереди и
ожиданием, ждёт конца длинного опроса.
"""
from __future__ import annotations

import sqlite3
import threading

import pytest

from awgbot.agent.kernel.events import queue as queue_mod
from awgbot.agent.kernel.events.outbox import CLAIM
from awgbot.proto import events_load

from . import _make
from .test_events_queue import CATALOG, TG, World


@pytest.fixture
def w(tmp_path):
    world = World(tmp_path)
    yield world
    world.kernel.close()


# ── письмо: отметка, занятие, сроки ──────────────────────────────────────────

def _raw_mailed(world: World, seq: int) -> str:
    other = sqlite3.connect(world.path, timeout=0.05)
    try:
        return str(other.execute("SELECT mailed FROM ev_outbox WHERE seq = ?", (seq,)).fetchone()[0])
    finally:
        other.close()


def test_a_letter_always_from_a_module_transaction_is_marked_and_lets_the_base_go(w):
    """Письмо «всегда» из транзакции модуля уходит после её коммита; его отметка закоммичена (видна другому
    соединению), поток вне транзакции, замок записи свободен — отправка не запирает базу."""
    w.mail()
    with w.kernel.tx(owner="health"):
        seq, = w.ev.emit("evt_health_access")
        assert w.letters == [], "письмо ушло до коммита действия"
    assert len(w.letters) == 1, "письмо «всегда» не ушло"
    mailed = _raw_mailed(w, seq)
    assert mailed and not mailed.startswith(CLAIM), "отметка письма не видна другому соединению или не итоговая"
    assert w.kernel.conn().in_transaction is False, "поток остался в транзакции после письма"
    other = sqlite3.connect(w.path, timeout=0.05)
    try:
        other.execute("INSERT INTO action_log (at, actor, op, target, outcome, req) "
                      "VALUES ('', 'cli:root', 'x.y', '', 'ok', '')")
        other.commit()
    finally:
        other.close()


def test_a_letter_is_claimed_before_it_goes_and_marked_after(w):
    """Пока письмо уходит, строка занята (второй такт его не пишет), но ушедшим не названа."""
    during: list[tuple[str, str]] = []

    class Mailer:
        def alert(self, text: str, queued_at: str, nobot: bool) -> bool:
            row, = w.q.pending()
            during.append((_raw_mailed(w, row.seq), row.mailed))
            return True

    w.q.mail_by(Mailer())
    seq, = w.ev.emit("evt_health_alarm", "", {"n": 1})
    w.clock.shift(minutes=20)
    assert w.q.escalate() == 1
    (raw, shown), = during
    assert raw.startswith(CLAIM) and shown == "", "письмо названо ушедшим до отправки"
    assert w.q.pending()[0].mailed == w.clock.moment(), "после отправки нет итоговой отметки"
    assert w.q.escalate() == 0


def test_a_claim_left_by_the_previous_life_of_the_process_is_dropped_and_the_letter_goes(w):
    """Процесс остановился между занятием письма и его отправкой: новая жизнь процесса пишет письмо — одно
    возможное повторное письмо лучше потерянной тревоги."""
    class Died(BaseException):
        pass

    class Dying:
        def alert(self, text: str, queued_at: str, nobot: bool) -> bool:
            raise Died()

    w.q.mail_by(Dying())
    w.ev.emit("evt_health_alarm", "", {"n": 1})
    w.clock.shift(minutes=20)
    with pytest.raises(Died):
        w.q.escalate()
    again = _make.queue(w.kernel, w.clock.clock, catalog=events_load.parse_all(CATALOG))
    again.mail_by(w)
    w._ok = True
    assert again.escalate() == 1 and len(w.letters) == 1, "занятие прежней жизни процесса потеряло письмо"
    assert again.escalate() == 0, "письмо ушло дважды"


def test_a_repeat_of_the_alarm_while_its_letter_goes_is_not_issued(w):
    """Повтор тревоги, пришедший, пока письмо о ней уходит, не выпускается: ждёт она же, с итогом письма."""
    repeats: list[tuple[int, ...]] = []

    class Mailer:
        def alert(self, text: str, queued_at: str, nobot: bool) -> bool:
            repeats.append(w.ev.emit("evt_health_alarm", "", {"n": 1}))
            return True

    w.q.mail_by(Mailer())
    first, = w.ev.emit("evt_health_alarm", "", {"n": 1})
    w.clock.shift(minutes=20)
    assert w.q.escalate() == 1 and repeats == [()]
    row, = w.q.pending()
    assert row.seq == first and row.mailed, "письмо ушло, а ждущая строка без его отметки"


def test_the_daily_purge_goes_on_by_batches_while_rows_are_there(w, monkeypatch):
    monkeypatch.setattr(queue_mod, "PURGE_BATCH", 2)
    old = [w.ev.emit("evt_health_note", "", {"n": i})[0] for i in range(7)]
    assert w.q.settle(TG, old, "delivered") == 7
    w.clock.shift(days=queue_mod.KEEP_DAYS + 1)
    assert w.q.purge() == 7 and w.q.recent(50) == (), "уборка сняла одну пачку и остановилась"
    monkeypatch.setattr(queue_mod, "KEEP_ROWS", 1)
    fresh = [w.ev.emit("evt_health_note", "", {"n": i})[0] for i in range(7)]
    assert w.q.settle(TG, fresh, "delivered") == 7
    assert w.q.purge() == 6 and [r.seq for r in w.q.recent(50)] == fresh[-1:], "потолок строк не удержан"


def test_the_purge_keeps_the_row_of_a_delivered_message_that_is_still_open(w, monkeypatch):
    """Вопрос без срока висит у человека дольше срока хранения: его доставленная строка — последняя по ключу
    обновляемого сообщения — остаётся (по ней следующее событие закроет сообщение, а владелец узнаёт, что вопрос
    уже сказан); закрытое сообщение и строки, которые сменила следующая, убираются как все."""
    monkeypatch.setattr(queue_mod, "KEEP_ROWS", 1)
    open_q, = w.ev.emit("evt_health_ask", "", {"n": 1})
    first, = w.ev.emit("evt_health_ask", "", {"n": 2})
    second, = w.ev.emit("evt_health_ask", "", {"n": 2})          # тот же ключ: прежняя строка — уже не последняя
    asked, = w.ev.emit("evt_health_ask", "", {"n": 3})
    w.q.settle(TG, [open_q, first, second, asked], "delivered")
    closed, = w.ev.emit("evt_health_ask_closed", "", {"n": 3})
    w.q.settle(TG, [closed], "delivered")
    notes = [w.ev.emit("evt_health_note", "", {"n": i})[0] for i in range(3)]
    w.q.settle(TG, notes, "delivered")
    w.clock.shift(days=queue_mod.KEEP_DAYS + 1)
    w.q.purge()
    assert [r.seq for r in w.q.recent(50)] == [open_q, second], "уборка сняла строку открытого сообщения " \
        "либо оставила закрытое или смененное"
    again, = w.ev.emit("evt_health_ask_closed", "", {"n": 1})
    w.q.settle(TG, [again], "delivered")
    w.clock.shift(days=queue_mod.KEEP_DAYS + 1)
    w.q.purge()
    assert [r.seq for r in w.q.recent(50)] == [second], "закрытое сообщение пережило уборку"


def test_an_emit_outside_a_transaction_holds_the_write_lock_from_its_first_read(w, monkeypatch):
    """«Уже говорилось» и запись строки — под одним замком записи: два потока не прочтут «не говорилось»
    оба и не выпустят событие «один раз» дважды."""
    inside, go = threading.Event(), threading.Event()
    said = w.q._outbox.said

    def slow_said(*args):
        got = said(*args)
        inside.set()
        go.wait(timeout=10)
        return got

    monkeypatch.setattr(w.q._outbox, "said", slow_said)
    issuer = threading.Thread(target=lambda: w.ev.emit("evt_health_once", "", {"n": 1}))
    issuer.start()
    try:
        assert inside.wait(timeout=10)
        other = sqlite3.connect(w.path, timeout=0)
        try:
            with pytest.raises(sqlite3.OperationalError):
                other.execute("BEGIN IMMEDIATE")
        finally:
            other.close()
    finally:
        go.set()
        issuer.join(timeout=10)
    monkeypatch.undo()
    assert w.ev.emit("evt_health_once", "", {"n": 1}) == (), "событие «один раз» выпущено второй раз"
    assert len(w.q.recent(10)) == 1


def test_a_reason_between_the_read_of_the_queue_and_the_wait_is_not_lost(w):
    """Номер повода читается до чтения очереди: событие, выпущенное между чтением и ожиданием, кончает
    ожидание сразу, в каком бы потоке оно ни шло."""
    since = w.q.mark()
    w.ev.emit("evt_health_note", "", {"n": 1})
    got: list[bool] = []
    waiter = threading.Thread(target=lambda: got.append(w.q.wait(10, since=since)))
    waiter.start()
    waiter.join(timeout=5)
    assert got == [True], "повод между чтением очереди и ожиданием потерян"
    assert w.q.wait(0, since=w.q.mark()) is False, "повода нет, а ожидание кончилось им"
