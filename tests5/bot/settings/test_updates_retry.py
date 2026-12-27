"""«⬆️ Обновления»: когда есть «🔁 Повторить» и когда проверка выпусков не нужна.

Цена ошибки: кнопка, на которую агент отвечает «обновлять нечего», или повтор, который ничего не делает; предел GitHub,
растраченный листанием настроек.
"""
from __future__ import annotations

from dataclasses import replace
from datetime import timedelta

import pytest

from awgbot.agent.updates.model import Blocked, GwStep, Reason, RunStep
from awgbot.render import hosts as host_words
from awgbot.render.settings import updates as words
from tests5.bot._entry import WHEN
from tests5.bot.settings._stand import stand
from tests5.bot.settings.test_updates import AIM, FOUND, IDLE, LEVEL, OPEN, PLAN, ROOT, SERVED, _datas, answers, gw, run

JUST = (WHEN - timedelta(seconds=30)).isoformat()
BLOCKED = replace(AIM, blocked=Blocked(why="migration_generation", tag="v5.0.1", generation=2, release_generation=3))


def not_back(run_id: str):
    return gw(1, "5.0.1", step=GwStep(run=run_id, target="v5.0.0" if not run_id else "v5.0.1", prev="v5.0.1" if not run_id
                                      else "v5.0.0", state="revert_failed", step="", error=Reason(why="gateway"),
                                      why="fleet" if run_id else "back", hold=False))


def _mine(h) -> list[str]:
    return [d for d in _datas(h) if d.startswith("upd:")]


@pytest.mark.parametrize("the_run, state, plan, fleet, want", [
    (run("rolled_back"), FOUND, BLOCKED, [], []),                    # под потолком переезда цели повтора нет
    (run("rollback_failed"), IDLE, LEVEL, [], ["upd:retry"]),        # сервер остался на выпуске хода: новее ничего нет
    (None, IDLE, PLAN, [not_back("")], ["upd:retry"]),               # не вернулся вслед за сервером
    (run("done"), IDLE, PLAN, [not_back("7")], []),                  # итог прежнего хода: повторять нечего
])
async def test_the_retry_stands_only_where_it_does_something(sockdir, the_run, state, plan, fleet, want):
    async with stand(sockdir, served=SERVED, answers=answers(state=state, plan=plan, the_run=the_run, fleet=fleet)) as h:
        await h.press(OPEN)
        assert _mine(h) == want


async def test_a_retry_is_not_offered_when_the_target_is_unknown(sockdir):
    async with stand(sockdir, served=SERVED, answers=answers(state=FOUND, the_run=run("rolled_back"))) as h:
        h.modules[ROOT].reset("plan").refuse("plan", "unavailable", {"via": "core", "why": "io"})
        await h.press(OPEN)
        assert _mine(h) == []


async def test_what_was_checked_a_moment_ago_is_not_checked_again(sockdir):
    async with stand(sockdir, served=SERVED, answers=answers(state=replace(IDLE, checked=JUST))) as h:
        await h.press(OPEN)
        assert not h.modules[ROOT].calls_of("check")


@pytest.mark.parametrize("checked, said", [(None, False), (IDLE.checked, True)])
async def test_a_build_is_called_foreign_only_when_the_releases_are_known(sockdir, checked, said):
    fleet = [gw(1, "5.0.0.7", release=False)]
    async with stand(sockdir, served=SERVED, answers=answers(state=replace(IDLE, checked=checked), fleet=fleet)) as h:
        await h.press(OPEN)
        assert (words.other_build("", "", "5.0.0.7").split("агент", 1)[1] in h.shown) is said


async def test_a_gateway_out_of_touch_is_not_among_the_returned(sockdir):
    """Шлюз 2 ещё на новой версии и без связи: вернулся один."""
    steps = [RunStep(slot=n, tag="v5.0.1") for n in (1, 2)]
    fleet = [gw(1, step=GwStep("7", "v5.0.1", "v5.0.0", "reverted", "", None, "fleet", False)),
             gw(2, "5.0.1", online=False, step=GwStep("7", "v5.0.1", "v5.0.0", "done", "", None, "fleet", True))]
    ended = run("rolled_back", steps=steps, restored=True, reason=Reason(why="gw_lost"))
    async with stand(sockdir, served=SERVED, answers=answers(state=FOUND, plan=AIM, the_run=ended, fleet=fleet)) as h:
        await h.press(OPEN)
        assert f"{host_words.who(False, 1)[0]} {host_words.returned(False)}" in h.shown
