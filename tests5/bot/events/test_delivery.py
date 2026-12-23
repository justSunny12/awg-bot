"""Доставка без повторов и потерь при сбоях: подтверждение по принятым исходам, сводка в журнале, сбой одной строки
не держит чат, строка доходит до каждого адреса, остановка посреди отправки.

Цена ошибки: сводка, повторённая на каждый отказ `ack`, — поток одинаковых сообщений; строка, признанная дошедшей
по одному чату, во второй не придёт никогда (живое сообщение навсегда на промежуточном шаге); строка, падающая
всякий раз, держит весь чат; отправка, разорванная остановкой без записи, уходит после старта второй раз.
"""
from __future__ import annotations

import asyncio
from typing import Any

from awgbot.agent.notify.eventq.model import Digest, Group
from awgbot.bot import live
from awgbot.bot.events import compose
from awgbot.bot.events.loop import Loop
from awgbot.bot.place import Place
from awgbot.bot.store import DbError
from awgbot.bot.store import sent as journal
from awgbot.bot.tg.pace import Backoff
from awgbot.proto.eventq import To
from tests5.bot._agent import sockdir, until  # noqa: F401 — фикстура
from tests5.bot._live import INFO
from tests5.bot.events._queue import Rig, admin, journaled, line, sent_ok
from tests5.kit.tg import Tg, net, ok

SLOW = (5.0, 30.0)                       # отступ после отказа: заметно длиннее темпа чата


def _digest() -> tuple[Digest, tuple[Any, ...]]:
    d = Digest(to=To(role="admin"), groups=(Group(name="service", count=3),), seqs=(5, 6, 7))
    return d, (line(5), line(6), line(7))


def _slow(r: Rig) -> None:
    """Цикл стенда с отступом `SLOW` после отказа агента."""
    r.loop = Loop(r.link, r.bot, r.db, pace=r.pace, forget=r.forgot.append, rezone=r._rezone,
                  username=lambda: INFO.username, pause=SLOW, net=Backoff(rnd=lambda: 0.5))


def _timed(rig: Rig, at: list[tuple[int, float]]) -> None:
    base = sent_ok()

    async def reply(tg: Tg, bot: Any, method: Any) -> Any:
        at.append((int(method.chat_id), rig.clock.now))
        return await base(tg, bot, method)
    rig.tg = Tg().on("sendMessage", reply).on("editMessageText", sent_ok(900)).on("editMessageReplyMarkup", ok(True))


async def test_a_digest_whose_ack_was_refused_once_is_one_message(sockdir, tmp_path):
    async with Rig(sockdir, tmp_path) as r:
        r.queue.refuse_ack = 1
        d, rows = _digest()
        r.queue.digest(d, *rows)
        r.start()
        await until(lambda: len(r.queue.acks) == 2)
        assert r.queue.acks == [((5, 6, 7), "delivered")] * 2
        assert len(r.sends()) == 1, "сводка в журнале: повтор — только подтверждением"
        await until(lambda: not any(journaled(r.db, e) for e in rows))


async def test_a_digest_accepted_in_part_drops_its_journal_and_a_row_that_no_longer_waits_is_not_sent_again(
        sockdir, tmp_path):
    async with Rig(sockdir, tmp_path) as r:
        r.queue.gone = {6}
        d, rows = _digest()
        r.queue.digest(d, *rows)
        r.start()
        await until(lambda: r.queue.acks)
        await until(lambda: not any(journaled(r.db, e) for e in rows))
        seen = len(r.queue.waits)
        await until(lambda: len(r.queue.waits) >= seen + 2)
        assert r.queue.acks == [((5, 6, 7), "delivered")], "исход сводки назван не один раз или строкой отдельно"
        assert len(r.sends()) == 1 and 6 not in r.queue.rows


async def test_a_digest_under_a_steadily_refused_ack_is_not_repeated_and_rounds_back_off(sockdir, tmp_path):
    async with Rig(sockdir, tmp_path) as r:
        _slow(r)
        r.queue.refuse_ack = 10**9
        d, rows = _digest()
        r.queue.digest(d, *rows)
        r.start()
        await until(lambda: len(r.queue.acks) >= 4)
        assert len(r.sends()) == 1
        assert r.clock.now >= 3.0 * (len(r.queue.acks) - 1), "между кругами — отступ, не сразу"


async def test_a_refused_ack_and_journal_do_not_repeat_the_row_every_second(sockdir, tmp_path, monkeypatch):
    def full(*a: Any, **kw: Any) -> None:
        raise DbError("DUMMY")
    monkeypatch.setattr(journal, "put", full)
    at: list[tuple[int, float]] = []
    rig = Rig(sockdir, tmp_path)
    _timed(rig, at)
    async with rig as r:
        _slow(r)
        r.queue.refuse_ack = 10**9
        r.queue.put(line(1))
        r.start()
        await until(lambda: len(at) >= 3)
        gaps = [b - a for (_, a), (_, b) in zip(at, at[1:])]
        assert min(gaps) >= 3.0, f"повтор — не чаще отступа: {gaps}"


async def test_a_row_failing_every_time_is_failed_other_and_the_next_row_of_the_chat_goes(sockdir, tmp_path,
                                                                                          monkeypatch):
    real = compose.note

    def broken(event: Any, **kw: Any) -> Any:
        if event.seq == 1:
            raise ValueError("input_value=DUMMY")
        return real(event, **kw)
    monkeypatch.setattr(compose, "note", broken)
    async with Rig(sockdir, tmp_path) as r:
        r.queue.put(line(1), line(2))
        r.start()
        await until(lambda: len(r.queue.acks) == 2)
        assert r.queue.outcomes() == {1: ["failed_other"], 2: ["delivered"]}
        assert [int(m.chat_id) for m in r.sends()] == [77]


async def test_a_row_reached_one_chat_before_the_network_fell_in_the_other_reaches_both(sockdir, tmp_path):
    first = asyncio.Event()
    base = sent_ok()
    tried: list[int] = []

    async def reply(tg: Tg, bot: Any, method: Any) -> Any:
        chat = int(method.chat_id)
        if chat == 77:
            first.set()
        elif not tried:
            tried.append(chat)
            await first.wait()                           # 77 успела получить строку 2, пока 78 ещё на строке 1
            return await net(connect=True)(tg, bot, method)
        return await base(tg, bot, method)
    rig = Rig(sockdir, tmp_path, Tg().on("sendMessage", reply).on("editMessageText", sent_ok(900)))
    rig.identity.answer("admin", admin(77, 78)).answer("get", admin(78, n=2))
    async with rig as r:
        r.queue.put(line(1, role="user", participant=2), line(2))
        r.start()
        await until(lambda: 2 not in r.queue.rows and 1 not in r.queue.rows)
        chats = [int(m.chat_id) for m in r.sends()]
        assert chats.count(77) == 1 and chats.count(78) == 3, chats
        assert r.queue.outcomes() == {1: ["failed_network", "delivered"], 2: ["delivered"]}


async def test_the_live_end_reaches_both_chats(sockdir, tmp_path, monkeypatch):
    real = live.deliver
    broke: list[int] = []

    async def flaky(link: Any, bot: Any, db: Any, place: Place, event: Any, note: Any, **kw: Any) -> Any:
        if place.chat == 78 and event.live_end and not broke:
            broke.append(place.chat)
            raise ConnectionError("DUMMY")
        return await real(link, bot, db, place, event, note, **kw)
    monkeypatch.setattr(live, "deliver", flaky)
    rig = Rig(sockdir, tmp_path)
    rig.identity.answer("admin", admin(77, 78))
    async with rig as r:
        r.queue.put(line(1, live="fleet:9"), line(2, live="fleet:9", end=True))
        r.start()
        await until(lambda: not r.queue.rows)
        edits = sorted(int(m.chat_id) for m in r.sends("editMessageText"))
        assert broke and edits == [77, 78], "последний шаг — в обоих чатах, без повтора в первом"
        assert r.queue.outcomes() == {1: ["delivered"], 2: ["delivered"]}


async def test_a_stop_in_the_middle_of_a_send_keeps_its_journal_and_the_next_start_does_not_resend(sockdir,
                                                                                                    tmp_path):
    release = asyncio.Event()
    base = sent_ok()

    async def slow(tg: Tg, bot: Any, method: Any) -> Any:
        await release.wait()
        return await base(tg, bot, method)
    async with Rig(sockdir, tmp_path, Tg().on("sendMessage", slow)) as r:
        r.queue.put(line(1))
        r.start()
        await until(lambda: len(r.sends()) == 1)
        assert r.task is not None
        r.task.cancel()
        release.set()
        await asyncio.gather(r.task, return_exceptions=True)
        assert journaled(r.db, line(1)) == {77} and r.queue.acks == []
        _slow(r)                                         # новый процесс на той же базе
        r.start()
        await until(lambda: r.queue.acks)
        assert r.queue.acks == [((1,), "delivered")] and len(r.sends()) == 1


async def test_an_addressee_whose_bindings_wrote_to_another_bot_waits_for_this_one(sockdir, tmp_path):
    from tests5.bot.events._queue import binding
    rig = Rig(sockdir, tmp_path)
    old = admin()
    old.bindings.append(binding(77, seen_by="telegram:1"))  # токен сменился: человек писал прежнему боту
    rig.identity.answer("admin", old)
    async with rig as r:
        r.queue.put(line(1))
        r.start()
        await until(lambda: len(r.queue.waits) >= 3)
        assert r.queue.acks == [] and r.sends() == [], "не узнать — не исход"
        r.identity.reset("admin").answer("admin", admin(77))
        await until(lambda: r.queue.acks)
        assert r.queue.acks == [((1,), "delivered")] and len(r.sends()) == 1
