"""Ровно один раз: строка, ушедшая в Telegram, второй раз не уходит — ни при отказе `ack`, ни при ответе 0, ни
после гибели процесса между отправкой и подтверждением; запись журнала снимает сверка, когда строки уже нет."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from awgbot.bot.store import sent as journal
from tests5.bot._agent import sockdir, until  # noqa: F401 — фикстура
from tests5.bot.events._queue import Rig, journaled, line


def _row(seq: int, *, chat: int = 77, sent_at: datetime | None = None) -> journal.Row:
    e = line(seq)
    return journal.Row(e.seq, e.eid, str(e.kind), str(e.at), chat,
                       (sent_at or datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat())


def _known(db: object, seq: int) -> bool:
    return bool(journaled(db, line(seq)))


async def test_a_refused_ack_after_the_send_is_only_acked_next_round(sockdir, tmp_path):
    async with Rig(sockdir, tmp_path) as r:
        r.queue.refuse_ack = 1
        r.queue.put(line(1))
        r.start()
        await until(lambda: len(r.queue.acks) == 2)
        assert r.queue.acks == [((1,), "delivered"), ((1,), "delivered")]
        assert len(r.sends()) == 1, "второго сообщения нет"
        await until(lambda: not _known(r.db, 1))


async def test_a_process_killed_between_send_and_ack_does_not_send_again(sockdir, tmp_path):
    async with Rig(sockdir, tmp_path) as r:
        journal.put(r.db, _row(1))                       # прежний процесс отправил и не успел подтвердить
        r.queue.put(line(1))
        r.start()
        await until(lambda: r.queue.acks)
        assert r.queue.acks == [((1,), "delivered")] and r.tg.sent == []
        assert r.queue.waitings >= 1, "на старте — сверка журнала"
        await until(lambda: not _known(r.db, 1))         # запись снимается после ответа `ack`


async def test_an_ack_answered_0_drops_the_journal_and_is_not_repeated(sockdir, tmp_path):
    """Ответ 0 — строка уже не ждала: повторять нечего, круг сдвинулся (без отступа)."""
    async with Rig(sockdir, tmp_path) as r:
        r.queue.gone.add(1)
        r.queue.put(line(1))
        rest = await r.loop.once()
        assert rest == 0.0, "круг с ответом 0 ушёл в отступ"
        assert r.queue.acks == [((1,), "delivered")] and len(r.sends()) == 1
        assert not _known(r.db, 1), "запись журнала осталась после ответа 0"


async def test_a_row_out_of_its_time_is_dropped_from_the_journal_by_the_check(sockdir, tmp_path):
    async with Rig(sockdir, tmp_path) as r:
        journal.put(r.db, _row(5))                       # строки 5 очередь больше не отдаёт
        r.start()
        await until(lambda: r.queue.waitings >= 1 and not _known(r.db, 5))
        assert r.queue.acks == [] and r.tg.sent == []


async def test_the_check_runs_again_after_each_hello(sockdir, tmp_path):
    async with Rig(sockdir, tmp_path) as r:
        r.start()
        await until(lambda: r.queue.waitings == 1 and len(r.queue.waits) >= 1)
        journal.put(r.db, _row(6))
        r.loop.connected()
        await until(lambda: r.queue.waitings == 2)
        await until(lambda: not _known(r.db, 6))


async def test_a_row_given_twice_in_one_answer_goes_once(sockdir, tmp_path):
    async with Rig(sockdir, tmp_path) as r:
        real = r.queue._batch

        def doubled(signal: int):                        # type: ignore[no-untyped-def]
            got = real(signal)
            return type(got)(events=got.events + got.events, digests=got.digests, signals=got.signals)
        r.queue._batch = doubled                         # type: ignore[method-assign]
        r.queue.put(line(1))
        r.start()
        await until(lambda: r.queue.acks)
        assert len(r.sends()) == 1 and r.queue.acks == [((1,), "delivered")]
