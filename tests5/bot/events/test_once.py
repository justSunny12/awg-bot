"""Ровно один раз: строка, ушедшая в Telegram, второй раз не уходит — ни при отказе `ack`, ни при ответе 0, ни
после гибели процесса между отправкой и подтверждением; запись журнала снимает сверка, когда строки уже нет."""
from __future__ import annotations

import asyncio
import sqlite3
from datetime import datetime, timedelta, timezone
from typing import Any

import pytest

from awgbot.bot.lists import msgs
from awgbot.bot.store import sent as journal
from tests5.bot._agent import LIMIT_S, sockdir, until  # noqa: F401 — фикстура
from tests5.bot._hops import Hops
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


# ── записи журнала снимаются разом, после последнего ответа круга ────────────

async def test_a_round_marks_each_send_and_takes_the_marks_off_with_one_write(sockdir, tmp_path, monkeypatch):
    """На строку — учёт посредника («Скрыть» под ней) и отметка отправки (её переживает гибель процесса), снятие
    отметок — одно на круг."""
    async with Rig(sockdir, tmp_path) as r:
        msgs.attach(r.bot, r.db, spawn=lambda job: job.close())
        r.queue.put(line(1), line(2), line(3))
        hops = Hops(r.db, monkeypatch)
        assert await r.loop.once() == 0.0
        assert r.queue.acks == [((n,), "delivered") for n in (1, 2, 3)] and len(r.sends()) == 3
        # первое `drop` — сверка на старте: снимать нечего, без записи
        assert hops.runs.count("drop") == 2 and hops.writes() == 3 * 2 + 1
        assert not any(_known(r.db, n) for n in (1, 2, 3))


async def test_one_row_is_three_writes(sockdir, tmp_path, monkeypatch):
    async with Rig(sockdir, tmp_path) as r:
        msgs.attach(r.bot, r.db, spawn=lambda job: job.close())
        r.queue.put(line(1))
        hops = Hops(r.db, monkeypatch)
        assert await r.loop.once() == 0.0
        assert hops.writes() == 3 and not _known(r.db, 1)


async def test_a_refused_ack_keeps_the_marks_of_its_row_and_of_the_rest_only(sockdir, tmp_path):
    async with Rig(sockdir, tmp_path) as r:
        r.queue.refuse_rows = {2}
        r.queue.put(line(1), line(2), line(3))
        assert await r.loop.once() is None, "круг с отказом — с отступом"
        assert [s for s, _ in r.queue.acks] == [(1,), (2,)]
        assert [_known(r.db, n) for n in (1, 2, 3)] == [False, True, True]
        assert await r.loop.once() == 0.0
        assert r.queue.acks[2:] == [((2,), "delivered"), ((3,), "delivered")]
        assert len(r.sends()) == 3, "второго сообщения нет ни у одной"
        assert not any(_known(r.db, n) for n in (1, 2, 3))


async def test_a_round_cut_between_acks_takes_off_the_marks_already_answered(sockdir, tmp_path, monkeypatch):
    async with Rig(sockdir, tmp_path) as r:
        reached = asyncio.Event()
        real = r.loop._ack

        async def stuck(item: Any, outcome: str) -> None:
            if item.seqs == (2,):
                reached.set()
                await asyncio.Event().wait()
            await real(item, outcome)
        monkeypatch.setattr(r.loop, "_ack", stuck)
        r.queue.put(line(1), line(2))
        task = r.start()
        await asyncio.wait_for(reached.wait(), LIMIT_S)
        assert _known(r.db, 1) and _known(r.db, 2)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert not _known(r.db, 1) and _known(r.db, 2)


async def test_marks_that_were_not_taken_off_do_not_send_again_and_go_with_the_check(sockdir, tmp_path, monkeypatch):
    async with Rig(sockdir, tmp_path) as r:
        r.queue.put(line(1), line(2))

        def broken(*_: object) -> None:
            raise sqlite3.OperationalError("DUMMY")
        with monkeypatch.context() as m:
            m.setattr(journal, "drop", broken)
            r.loop._recheck = False
            assert await r.loop.once() is None
        assert [s for s, _ in r.queue.acks] == [(1,), (2,)] and _known(r.db, 1) and _known(r.db, 2)
        r.loop.connected()
        await r.loop.once()
        assert not _known(r.db, 1) and not _known(r.db, 2) and len(r.sends()) == 2 and len(r.queue.acks) == 2
