"""Записи живых сообщений ходов, которых у агента нет: `awg-bot rollback` вернул базу бота снимком посреди хода.

Цена ошибки: запись остаётся навсегда; либо снята запись идущего хода — и его следующая строка приходит вторым сообщением.
"""
from __future__ import annotations

import dataclasses

import pytest

from awgbot.agent.notify.eventq import api as eventq_api
from awgbot.agent.updates import api as updates_api
from awgbot.bot.fleet import leftover, running
from awgbot.bot.store import live as records
from awgbot.proto import events as ev
from awgbot.proto.errors import ApiError, RemoteError
from tests5.bot.events._kit import event
from tests5.bot.fleet.test_hosts import RUN, run
from tests5.bot.settings._stand import UID, stand

AT = "2026-12-26T12:00:00+00:00"
SERVED = {"updates": (updates_api.Api, ("run",)), "notify.eventq": (eventq_api.Api, ("waiting",))}
OLD, NOW, JOIN = running.key("dead"), running.key(RUN), "join:1:9"


def _held(h) -> set[tuple[str, int]]:
    return {(key, chat) for key in (OLD, NOW, JOIN) for chat in (UID, 8) if records.of(h.s.db, key, chat) is not None}


def _bind(h, *keys: tuple[str, int]) -> None:
    for key, chat in keys:
        records.bind(h.s.db, key, chat, 500, AT)


@pytest.mark.parametrize("known, left", [(None, {(JOIN, UID)}), (run("done"), {(JOIN, UID), (NOW, UID)})], ids=["none", "other"])
async def test_records_of_runs_the_agent_does_not_know_are_dropped(sockdir, known, left):
    async with stand(sockdir, served=SERVED, answers={"updates": {"run": known}, "notify.eventq": {"waiting": []}}) as h:
        _bind(h, (OLD, UID), (NOW, UID), (JOIN, UID))
        await leftover.close(h.s.link, h.s.db)
        assert _held(h) == left


async def test_an_unknown_run_closes_nothing(sockdir):
    async with stand(sockdir, served=SERVED, answers={"notify.eventq": {"waiting": []}}) as h:
        _bind(h, (OLD, UID))
        h.modules["updates"].refuse("run", "unavailable", {})
        with pytest.raises(RemoteError):
            await leftover.close(h.s.link, h.s.db)
        assert _held(h) == {(OLD, UID)}


async def test_unread_waiting_lines_close_nothing_and_a_waiting_line_keeps_its_record(sockdir):
    async with stand(sockdir, served=SERVED, answers={"updates": {"run": None}}) as h:
        _bind(h, (OLD, UID))
        q = h.modules["notify.eventq"]
        q.refuse("waiting", "unavailable", {})
        with pytest.raises(RemoteError):
            await leftover.close(h.s.link, h.s.db)
        assert _held(h) == {(OLD, UID)}
        last = dataclasses.replace(event(ev.evt_softwareUpdate_fleet_progress, "done", fields={"run": "dead", "tag": "5.0.1"}),
                                   live=OLD, live_end=True)
        q.reset("waiting").answer("waiting", [last])
        await leftover.close(h.s.link, h.s.db)
        assert _held(h) == {(OLD, UID)}, "итог хода ещё ждёт доставки — запись закроет он"


async def test_the_next_chat_is_asked_when_the_first_is_refused(sockdir):
    async with stand(sockdir, served=SERVED, answers={"notify.eventq": {"waiting": []}}) as h:
        _bind(h, (OLD, 8), (OLD, UID))
        said = iter((True, False))

        def answer():
            if next(said):
                raise ApiError("denied", {})
            return None
        h.modules["updates"].answer_with("run", answer)
        await leftover.close(h.s.link, h.s.db)
        assert _held(h) == set()
        assert [actor for op, actor in h.s.agent.actors if op == "updates.run"] == ["telegram:8", f"telegram:{UID}"]


async def test_without_records_the_agent_is_not_asked(sockdir):
    async with stand(sockdir, served=SERVED) as h:
        _bind(h, (JOIN, UID))
        await leftover.close(h.s.link, h.s.db)
        assert h.modules["updates"].calls_of("run") == []
