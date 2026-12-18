"""Набор обновлений: шлюзы своей линии по одному (резервные первыми, активный последним), затем сервер; откат набора
с конца; повтор; догон вне хода; ход переживает перезапуск агента.

Цена ошибки: активный шлюз VPN-транзита обновляется первым — трафик пользователей рвётся на весь ход; шлюз другой
линии получает команду, которую не понимает, и набор ждёт его до срока; шлюз отказал или молчит — набор идёт
дальше, и половина шлюзов на новом выпуске, половина на старом; после отказа откат идёт не с конца или не идёт
вовсе; перезапуск агента посреди хода начинает ход заново и повторно ставит обновлённые шлюзы; ход начинается,
пока идёт установка (в том числе ход переходного пакета) или пока подключается шлюз; второе нажатие «⬆️ Обновить»
запускает второй ход; «шлюз обновился» после догона не приходит.
"""
from __future__ import annotations

import dataclasses
import logging

import pytest

from awgbot.agent.migration.model import Generation, MigrationState
from awgbot.agent.slots.model import JoinRelease
from awgbot.agent.updates._fleet.common import START_GRACE_S
from awgbot.agent.updates.model import FleetGw, Plan
from awgbot.agent.updates.store import Store
from awgbot.proto.types import IfName
from tests5.kit import refused

from ._make import NEWER, NEWEST, OLDER, OTHER_LINE, REPO, VERSION, Gw, accept_apply, archive_of, bare, host_state, \
    release_as, releases_port, rider, upd_ack

FAIL = {"c": "install", "d": "DUMMY installer said no"}


def _fleet(make, *gws: Gw, active: int | None = None, target: str = NEWER):
    u = make(*gws, active=active)
    u.p.gh.add(VERSION)
    u.p.gh.add(target)
    return u


def _start(u, target: str = NEWER) -> str:
    run = u.api.fleet_start("v" + target)
    assert run, "ход не начат"
    return run


def _step(u) -> tuple[int, dict]:
    """Такт набора и последняя команда шага, ушедшая шлюзу."""
    u.st.tick("updates.fleet")
    words = u.p.fleet.words("upd")
    assert words, "шлюзу не ушло ни одной команды"
    return words[-1]


def _done(u, slot: int, cmd: dict, version: str = NEWER) -> None:
    upd_ack(u.st, slot, cmd, "done", version=version)


def _progress(u) -> list[str]:
    return [e.variant for e in u.st.events.of("evt_softwareUpdate_fleet_progress")]


# ── начало хода ──────────────────────────────────────────────────────────────

def test_the_start_answers_a_run_number_tells_started_and_wakes_the_tick(make):
    u = _fleet(make, Gw(1))
    run = _start(u)
    started = u.st.events.of("evt_softwareUpdate_fleet_progress")
    assert [(e.variant, e.fields["run"], e.fields["tag"]) for e in started] == [("started", run, NEWER)]
    assert ("wake", "updates.fleet", 0, 0) in u.st.sched.requests, "такт набора не разбужен сразу"
    assert u.api.running() is True and u.api.run().id == run


def test_the_start_reads_a_fresh_list_first(make):
    u = _fleet(make, Gw(1))
    _start(u)
    assert u.p.gh.asked, "ход начат по старому списку выпусков"


def test_github_down_at_the_start_is_check_and_no_run(make):
    u = _fleet(make, Gw(1))
    u.p.gh.down = True
    e = refused(u.api.fleet_start, "v" + NEWER)
    assert (e.name, e.data["why"]) == ("unavailable", "check")
    assert u.api.run() is None and u.st.events.of("evt_softwareUpdate_fleet_progress") == []


def test_a_second_press_is_running(make):
    u = _fleet(make, Gw(1))
    _start(u)
    e = refused(u.api.fleet_start, "v" + NEWER)
    assert (e.name, e.data["why"]) == ("busy", "running"), "второе нажатие начало второй ход"


@pytest.mark.parametrize("tag, why", [(OLDER, "older"), (OTHER_LINE, "line"), (VERSION, "nothing")])
def test_a_target_the_fleet_does_not_take_is_refused(make, tag, why):
    u = make(Gw(1))
    u.p.gh.add(VERSION)
    u.p.gh.add(OLDER)
    u.p.gh.add(OTHER_LINE, line=OTHER_LINE)
    e = refused(u.api.fleet_start, "v" + tag)
    assert (e.name, e.data["why"]) == ("failed", why)
    assert u.api.run() is None and u.p.fleet.said == []


def test_another_line_names_both_lines(make):
    u = make(Gw(1))
    u.p.gh.add(VERSION)
    u.p.gh.add(OTHER_LINE, line=OTHER_LINE)
    e = refused(u.api.fleet_start, "v" + OTHER_LINE)
    assert (bare(str(e.data["line"])), bare(str(e.data["own"]))) == (OTHER_LINE, "5.0.0")


def test_a_moved_target_is_changed(make):
    """Кнопка вела на выпуск, а свежий список назвал целью другой — открыть заново."""
    u = _fleet(make, Gw(1))
    u.api.check()
    u.p.gh.add(NEWEST, requires=VERSION)
    e = refused(u.api.fleet_start, "v" + NEWER)
    assert (e.name, e.data["why"]) == ("failed", "changed")


@pytest.mark.parametrize("what", ["join", "rekey"])
def test_a_joining_gateway_or_a_rekey_holds_the_start(make, what):
    u = _fleet(make, Gw(1))
    if what == "join":
        u.p.fleet.joining = True
    else:
        u.p.fleet.rekeying.add(1)
    e = refused(u.api.fleet_start, "v" + NEWER)
    assert (e.name, e.data["why"]) == ("busy", "links")


@pytest.mark.parametrize("op", ["fleet_start", "fleet_retry", "fleet_gw_retry"])
def test_an_installation_in_progress_refuses_installing(make, op):
    """Замок установки держит и ход переходного пакета: кнопка «⬆️ Обновить» — отказ «занято»."""
    u = _fleet(make, Gw(1))
    host_state(u.p, busy=True)
    args = {"fleet_start": ("v" + NEWER,), "fleet_retry": (), "fleet_gw_retry": (1,)}[op]
    e = refused(getattr(u.api, op), *args)
    assert (e.name, e.data["why"]) == ("busy", "installing")
    assert u.p.fleet.said == []


def test_installation_state_unknown_is_a_refusal_not_free(make):
    u = _fleet(make, Gw(1))
    u.p.host.reset("update.state").refuse("update.state", "failed", why="exit")
    e = refused(u.api.fleet_start, "v" + NEWER)
    assert (e.name, e.data["via"], e.data["op"]) == ("unavailable", "core", "update.state")
    assert u.api.run() is None


# ── ход ──────────────────────────────────────────────────────────────────────

def test_reserves_go_first_the_active_last_then_the_server(make):
    u = _fleet(make, Gw(1), Gw(2), Gw(3), active=2)
    run = _start(u)
    got = accept_apply(u.p)
    for _ in range(3):
        slot, cmd = _step(u)
        assert (cmd["id"], cmd["why"], cmd["hold"]) == (cmd["id"], "fleet", True) and bare(cmd["target"]) == NEWER
        _done(u, slot, cmd)
    assert u.p.fleet.order() == [1, 3, 2], "активный шлюз VPN-транзита обновлён не последним"
    u.st.tick("updates.fleet")
    assert len(got) == 1 and got[0].hold == run, "после шлюзов не встал сервер (или встал не шагом хода)"


def test_a_gateway_of_another_line_and_an_offline_one_are_not_participants(make):
    u = _fleet(make, Gw(1), Gw(4, usable=False), Gw(5, online=False))
    u.api.check()                                        # «из выпуска» судит сохранённый список (как в 4.2.0)
    by = {g.slot: g for g in u.api.gateways()}
    assert (by[1].participant, by[4].participant, by[5].participant) == (True, False, False)
    _start(u)
    accept_apply(u.p)
    slot, cmd = _step(u)
    _done(u, slot, cmd)
    u.st.tick("updates.fleet")
    assert u.p.fleet.order() == [1], "команда ушла шлюзу другой линии или не на связи"


def test_the_gateways_are_listed_in_slot_order(make):
    u = make(Gw(3), Gw(1), Gw(2))
    assert [g.slot for g in u.api.gateways()] == [1, 2, 3]
    assert u.api.gateway(9) is None


def test_progress_steps_are_told_in_one_live_message(make):
    u = _fleet(make, Gw(1), Gw(2))
    _start(u)
    accept_apply(u.p)
    slot, cmd = _step(u)
    _done(u, slot, cmd)
    _step(u)
    steps = u.st.events.of("evt_softwareUpdate_fleet_progress")
    assert {e.fields["run"] for e in steps} == {u.api.run().id}, "ход говорит не одним обновляемым сообщением"
    assert "step" in _progress(u)


def test_a_gateway_failure_rolls_the_fleet_back_from_the_end(make):
    u = _fleet(make, Gw(1), Gw(2), Gw(3))
    _start(u)
    s1, c1 = _step(u)
    _done(u, s1, c1)
    s2, c2 = _step(u)
    _done(u, s2, c2)
    s3, c3 = _step(u)
    upd_ack(u.st, s3, c3, "failed", version=VERSION, why=FAIL)
    u.st.tick("updates.fleet")
    reverts = u.p.fleet.words("upd_revert")
    assert [s for s, _ in reverts][:1] == [s2], "откат пошёл не с конца"
    assert all(bare(b["to"]) == VERSION for _, b in reverts)
    assert "rolling_back" in _progress(u)
    upd_ack(u.st, s2, reverts[0][1], "reverted", version=VERSION)
    u.st.tick("updates.fleet")
    reverts = u.p.fleet.words("upd_revert")
    assert [s for s, _ in reverts] == [s2, s1], "откат шёл не по одному с конца"
    upd_ack(u.st, s1, reverts[1][1], "reverted", version=VERSION)
    u.st.tick("updates.fleet")
    run = u.api.run()
    assert run.state == "rolled_back" and run.failed_slot == s3
    assert (run.reason.why, run.reason.code) == ("gateway", "install")
    final = u.st.events.of("evt_softwareUpdate_fleet_progress")[-1]
    # какой шлюз сорвал ход, итог называет чтением хода (`Run.failed_slot` выше); поле `slot?` события — шаг в пути
    assert (final.variant, final.fields["reason"], final.fields["code"]) == ("rolled_back", "gateway", "install")
    assert "update.apply" not in u.p.host.ops(), "сервер обновлён после отказа шлюза"


def test_a_silent_gateway_rolls_the_fleet_back_after_thirty_minutes(make):
    u = _fleet(make, Gw(1), Gw(2))
    _start(u)
    s1, c1 = _step(u)
    u.st.clock.shift(minutes=29)
    u.st.tick("updates.fleet")
    assert u.api.run().state == "running", "ход откатился раньше срока ответа шлюза"
    u.st.clock.shift(minutes=2)
    u.st.tick("updates.fleet")
    run = u.api.run()
    assert run.state in ("rolling_back", "rolled_back") and run.reason.why == "gw_no_answer"
    assert run.failed_slot == s1
    assert u.p.fleet.order() == [s1], "набор пошёл дальше молчащего шлюза"


def test_the_tick_asks_to_be_woken_at_the_answer_deadline(make):
    u = _fleet(make, Gw(1))
    _start(u)
    sent = u.st.clock.now()
    u.st.tick("updates.fleet")
    at = u.st.sched.asked.get("updates.fleet")
    assert at is not None, "такт не назвал срока ответа шлюза"
    from datetime import datetime, timedelta
    assert datetime.fromisoformat(at) <= sent + timedelta(minutes=30), "срок ответа шлюза — позже 30 минут"


def test_the_retry_after_a_rollback_is_a_new_run(make):
    u = _fleet(make, Gw(1))
    first = _start(u)
    s1, c1 = _step(u)
    upd_ack(u.st, s1, c1, "failed", version=VERSION, why=FAIL)
    u.st.tick("updates.fleet")
    assert u.api.run().state in ("rolled_back", "rolling_back")
    u.st.tick("updates.fleet")
    again = u.api.fleet_retry()
    assert again and again != first, "повтор — тот же ход"
    assert _progress(u).count("started") == 2


def test_nothing_to_retry_is_none(make):
    u = _fleet(make, Gw(1))
    assert u.api.fleet_retry() is None


def test_the_run_survives_a_restart_of_the_agent(make):
    """Перезапуск посреди хода: ход продолжается со следующего шлюза, обновлённый не трогается."""
    u = _fleet(make, Gw(1), Gw(2))
    run = _start(u)
    s1, c1 = _step(u)
    _done(u, s1, c1)
    u.restart()
    u.st.start()
    assert u.api.run().id == run and u.api.running()
    _step(u)
    assert u.p.fleet.order() == [s1, 2], "после перезапуска ход начат заново или пропустил шлюз"


def test_a_reconnecting_gateway_gets_the_unanswered_command_again_with_its_number(make):
    u = _fleet(make, Gw(1))
    _start(u)
    s1, c1 = _step(u)
    again = rider(u.st).opened(s1, VERSION)
    resent = [b for k, b in again if k == "upd"]
    assert resent and resent[0]["id"] == c1["id"], "переподключившийся шлюз не получил команду тем же номером"


def test_an_unknown_ack_state_is_skipped(make):
    u = _fleet(make, Gw(1))
    _start(u)
    s1, c1 = _step(u)
    upd_ack(u.st, s1, c1, "downloading_more")
    u.st.tick("updates.fleet")
    assert u.api.run().state == "running", "незнакомое состояние ответа шлюза сорвало ход"


def test_the_run_is_done_after_the_new_server_confirms_its_life(make):
    u = _fleet(make, Gw(1))
    _start(u)
    accept_apply(u.p)
    s1, c1 = _step(u)
    _done(u, s1, c1)
    u.st.tick("updates.fleet")
    assert "update.apply" in u.p.host.ops()
    release_as(u.monkeypatch, NEWER)
    u.p.marks.guard(NEWER)
    u.p.host.answer("update.alive", None)
    u.p.host.answer("update.commit", None)
    u.restart()
    u.st.start()
    assert u.api.running() is True
    assert not {k for k, _ in u.st.events.kinds()} & {"evt_softwareUpdate_applied", "evt_softwareUpdate_not_applied"}, \
        "шаг сервера внутри хода сказан отдельным итогом обновления — о нём говорит ход (как в 4.2.0)"
    u.api.alive("telegram")
    u.p.marks.drop("update-guard")                       # сторож снят службой хоста по отметке жизни
    u.st.tick("updates.fleet")
    assert [s for s, _ in u.p.fleet.words("upd_commit")] == [s1], "шлюзу не сказано зафиксировать набор"
    assert "update.commit" in u.p.host.ops()
    assert u.st.events.of("evt_softwareUpdate_fleet_progress")[-1].variant == "done"
    assert u.api.running() is False


def test_a_gateway_newer_than_the_release_is_not_led_down_by_the_run(make):
    """Шлюз новее версии шлюза в выпуске набора (обновлён руками, выпуск шлюзов снят): ход ему команды не шлёт —
    понижение шлюз отверг бы, и отказ откатил бы весь набор; сервер обновляется."""
    u = _fleet(make, Gw(1, version=NEWEST), target=NEWER)
    _start(u)
    accept_apply(u.p)
    u.st.tick("updates.fleet")
    assert u.p.fleet.words("upd") == [], "шлюзу новее выпуска набора ушла команда вниз"
    assert "update.apply" in u.p.host.ops(), "ход не дошёл до шага сервера"
    assert u.api.run().state == "running"


# ── порты слотов ─────────────────────────────────────────────────────────────

def test_the_releases_port_tells_a_running_fleet(make):
    u = _fleet(make, Gw(1))
    port = releases_port(u.st)
    assert port.running() is False
    _start(u)
    assert port.running() is True, "смена ключей и подключение не ждут идущего набора"


def test_the_releases_port_tells_a_command_in_flight_outside_a_run(make):
    """Команда шлюзу вне хода (следование) в пути — `in_flight`, хода при этом нет; шлюз ответил итогом — не в пути."""
    u = _behind(make)
    port = releases_port(u.st)
    assert port.in_flight() is False
    u.st.tick("updates.fleet")
    sent = u.p.fleet.words("upd")
    assert len(sent) == 1
    assert (port.running(), port.in_flight()) == (False, True), "команда вне хода в пути, а порт её не видит"
    upd_ack(u.st, 1, sent[0][1], "done", version=VERSION)
    u.st.tick("updates.fleet")
    assert port.in_flight() is False


def test_the_releases_port_tells_a_step_of_the_run_in_flight(make):
    u = _fleet(make, Gw(1))
    port = releases_port(u.st)
    _start(u)
    u.st.tick("updates.fleet")
    assert u.p.fleet.words("upd") and port.in_flight() is True


def test_the_releases_port_names_the_release_for_a_joining_gateway(make):
    u = make()
    port = releases_port(u.st)
    assert port.for_join() is None, "выпуск для подключения назван до чтения выпусков"
    u.p.gh.add(VERSION)
    u.p.gh.add(NEWER)                                    # новее сервера: подключение ставит шлюз всё равно на его версию
    u.api.check()
    got = port.for_join()
    assert isinstance(got, JoinRelease) and bare(got.version) == VERSION and got.kit is False
    assert got.repo == REPO, "команда подключения взяла бы установщик не из репозитория выпусков модуля"


def test_the_join_release_names_the_repository_setting(make):
    """Репозиторий в команде подключения — настройка `updates.repo`, а не строка в коде слотов."""
    u = make(settings={"updates.repo": "example-org/awg-fork"})
    u.p.gh.repo = "example-org/awg-fork"
    u.p.gh.add(VERSION)
    u.api.check()
    got = releases_port(u.st).for_join()
    assert got is not None and got.repo == "example-org/awg-fork"


def test_a_removed_slot_leaves_the_fleet_on_the_next_tick(make):
    u = make(Gw(1), Gw(2))
    assert u.api.gateway(2) is not None
    del u.p.fleet.gws[2]
    u.st.commit_of("slots")
    assert "updates.fleet" in u.st.sched.woken()
    u.st.sched.run_woken()
    assert u.api.gateway(2) is None and [g.slot for g in u.api.gateways()] == [1]


# ── догон вне хода ───────────────────────────────────────────────────────────

def _behind(make):
    u = make(Gw(1, version=OLDER))
    u.p.gh.add(OLDER)
    u.p.gh.add(VERSION)
    u.api.check()
    return u


def test_a_gateway_behind_a_server_updated_by_hand_follows_it_up_and_is_told_once(make):
    """Хода не было, сервер новее шлюза (обновлён сам) — следование, как в 4.2.0: на проводе — команда вне хода
    (`catchup`), итог — `evt_gateway_followed` вариантом `up`."""
    u = _behind(make)
    u.st.tick("updates.fleet")
    sent = u.p.fleet.words("upd")
    assert len(sent) == 1 and sent[0][1]["why"] == "catchup" and bare(sent[0][1]["target"]) == VERSION
    assert sent[0][1]["hold"] is False, "следование держит прежнее, как шаг хода"
    upd_ack(u.st, 1, sent[0][1], "done", version=VERSION)
    u.st.tick("updates.fleet")
    told = u.st.events.of("evt_gateway_followed")
    assert [(e.variant, e.fields["slot"]["id"], e.fields["version"]) for e in told] == [("up", 1, VERSION)]
    assert u.st.events.of("evt_gateway_caught_up") == []
    u.st.tick("updates.fleet")
    assert len(u.st.events.of("evt_gateway_followed")) == 1, "«шлюз последовал» сказано дважды"


def test_a_gateway_follows_the_server_version_and_not_the_newest_release(make):
    """Вне хода шлюз ведётся к версии сервера, а не к новейшему выпуску списка: новее сервера ведёт только ход."""
    u = make(Gw(1, version=OLDER))
    for v in (OLDER, VERSION, NEWER):
        u.p.gh.add(v)
    u.api.check()
    u.st.tick("updates.fleet")
    sent = u.p.fleet.words("upd")
    assert [bare(b["target"]) for _s, b in sent] == [VERSION]


def test_a_server_version_missing_from_the_list_leads_no_gateway_and_says_so_once(make, caplog):
    """Сервер на выпуске, которого в списке нет (удалён с GitHub, в списке только его хотфикс): выпуск набора назван,
    но вести шлюзы не к чему — команд нет; строка журнала одна на значение, а не на каждый такт."""
    caplog.set_level(logging.WARNING, logger="awgbot.agent.updates")
    u = make(Gw(1, version=OLDER))
    u.p.gh.add(OLDER)
    u.p.gh.add(VERSION + ".1")
    u.api.check()
    assert bare(u.api.release()) == VERSION, "сервер на базе хотфикса — не на сборке из выпуска"
    caplog.clear()
    u.st.tick("updates.fleet")
    rider(u.st).opened(1, OLDER)                         # приветствие будит такт: вне хода он идёт снова
    u.st.tick("updates.fleet")
    assert u.p.fleet.words("upd") == []
    lines = [r for r in caplog.records if r.levelno == logging.WARNING and r.module == "outside"]
    assert len(lines) == 1 and VERSION in lines[0].getMessage()


def test_a_gateway_that_missed_the_run_catches_up_and_is_told_once(make):
    """Шлюз был не на связи весь ход (не участник), ход зафиксирован — вернувшись, он догоняет выпуск хода."""
    u = _fleet(make, Gw(1), Gw(2))
    u.p.fleet.gws[2].online = False
    _start(u)
    s1, c1 = _step(u)
    _done(u, s1, c1)
    accept_apply(u.p)
    u.st.tick("updates.fleet")                           # шаг сервера
    release_as(u.monkeypatch, NEWER)
    u.p.marks.guard(NEWER)
    u.p.host.answer("update.alive", None)
    u.p.host.answer("update.commit", None)
    u.restart()
    u.st.start()
    u.api.alive("telegram")
    u.p.marks.drop("update-guard")                       # сторож снят службой хоста по отметке жизни
    u.st.clock.shift(seconds=START_GRACE_S + 1)          # окно старта кончилось: шлюз 2 вне связи и ход не держит
    u.st.tick("updates.fleet")
    assert u.api.run().state == "done"
    n = len(u.p.fleet.words("upd"))
    u.p.fleet.gws[2].online = True
    rider(u.st).opened(2, VERSION)                       # шлюз вышел на связь прежней версией
    u.st.tick("updates.fleet")
    sent = u.p.fleet.words("upd")[n:]
    assert [(s, b["why"], bare(b["target"])) for s, b in sent] == [(2, "catchup", NEWER)], "пропустивший ход не догнан"
    upd_ack(u.st, 2, sent[0][1], "done", version=NEWER)
    u.st.tick("updates.fleet")
    told = u.st.events.of("evt_gateway_caught_up")
    assert [(e.fields["slot"]["id"], e.fields["version"]) for e in told] == [(2, NEWER)]
    u.st.tick("updates.fleet")
    assert len(u.st.events.of("evt_gateway_caught_up")) == 1, "«шлюз догнал» сказано дважды"


def test_a_failed_catchup_is_told_with_its_code_and_retried(make):
    u = _behind(make)
    u.st.tick("updates.fleet")
    cmd = u.p.fleet.words("upd")[0][1]
    upd_ack(u.st, 1, cmd, "failed", version=OLDER, why=FAIL)
    u.st.tick("updates.fleet")
    told = u.st.events.of("evt_gateway_catchup_failed")
    assert [(e.variant, e.fields["reason"], e.fields["code"], e.fields["tries"]) for e in told] == \
        [("retry", "gateway", "install", 1)]
    step = u.api.gateway(1).step
    assert step is not None and step.next_at is not None and step.final is False



def test_a_gateway_ack_carries_reason_data_to_the_record_and_catchup_event(make):
    u = _behind(make)
    u.st.tick("updates.fleet")
    cmd = u.p.fleet.words("upd")[0][1]
    upd_ack(u.st, 1, cmd, "refused", version=OLDER, why={"c": "older", "k": "v9.0.1", "n": 3, "d": "DUMMY"})
    error = Store(u.st.kernel).gw(1)["error"]
    assert error == {"why": "gateway", "code": "older", "key": "v9.0.1", "n": 3, "detail": "DUMMY"}
    reason = u.api.gateway(1).step.error
    assert (reason.key, reason.n) == ("v9.0.1", 3)
    (said,) = u.st.events.of("evt_gateway_catchup_failed")
    assert {k: said.fields[k] for k in ("reason", "code", "key", "os")} == {
        "reason": "gateway", "code": "older", "key": "v9.0.1", "os": "DUMMY"}
    assert "generation" not in said.fields


def test_a_gateway_generation_failure_carries_its_number_through_rollback(make):
    u = _fleet(make, Gw(1), Gw(2))
    _start(u)
    s1, c1 = _step(u)
    _done(u, s1, c1)
    s2, c2 = _step(u)
    upd_ack(u.st, s2, c2, "refused", version=VERSION, why={"c": "generation", "n": 3})
    u.st.tick("updates.fleet")
    rolling = [e for e in u.st.events.of("evt_softwareUpdate_fleet_progress") if e.variant == "rolling_back"]
    assert rolling and rolling[-1].fields["generation"] == 3 and rolling[-1].fields["n"] <= rolling[-1].fields["total"]
    (slot, revert), = u.p.fleet.words("upd_revert")
    upd_ack(u.st, slot, revert, "reverted", version=VERSION)
    u.st.tick("updates.fleet")
    final = u.st.events.of("evt_softwareUpdate_fleet_progress")[-1]
    assert (final.variant, final.fields["code"], final.fields["generation"]) == ("rolled_back", "generation", 3)


def test_the_catchup_retry_by_button_goes_on_the_next_tick(make):
    u = _behind(make)
    u.st.tick("updates.fleet")
    upd_ack(u.st, 1, u.p.fleet.words("upd")[0][1], "failed", version=OLDER, why=FAIL)
    u.st.tick("updates.fleet")
    n = len(u.p.fleet.words("upd"))
    u.api.fleet_gw_retry(1)
    assert "updates.fleet" in u.st.sched.woken() or ("wake", "updates.fleet", 0, 0) in u.st.sched.requests
    u.st.tick("updates.fleet")
    assert len(u.p.fleet.words("upd")) == n + 1, "догон по кнопке ждал срока повтора"


def test_the_retry_without_a_run_wakes_the_tick_for_the_catchups(make):
    """«Повторить» на старом итоге, когда хода уже нет: сброшенные догоны идут следующим тактом, а не сроком."""
    u = _behind(make)
    u.st.tick("updates.fleet")
    upd_ack(u.st, 1, u.p.fleet.words("upd")[0][1], "failed", version=OLDER, why=FAIL)
    u.st.tick("updates.fleet")
    n = len(u.p.fleet.words("upd"))
    assert u.api.fleet_retry() is None
    assert "updates.fleet" in u.st.sched.woken() or ("wake", "updates.fleet", 0, 0) in u.st.sched.requests, \
        "повтор без хода не разбудил такт"
    u.st.tick("updates.fleet")
    assert len(u.p.fleet.words("upd")) == n + 1, "сброшенный догон ждал срока повтора"


def test_the_catchup_retry_is_refused_during_a_run_and_when_nothing_to_retry(make):
    u = _fleet(make, Gw(1))
    e = refused(u.api.fleet_gw_retry, 1)
    assert e.data["why"] == "nothing"
    _start(u)
    e = refused(u.api.fleet_gw_retry, 1)
    assert e.data["why"] == "running"


def test_no_new_command_goes_while_an_installation_is_in_progress(make):
    """Пока замок установки занят (в том числе ходом переходного пакета), такт догона не шлёт — ждёт конца."""
    u = _behind(make)
    host_state(u.p, busy=True)
    u.st.tick("updates.fleet")
    assert u.p.fleet.words("upd") == [], "команда догона ушла посреди установки"
    host_state(u.p, busy=False)
    u.st.tick("updates.fleet")
    assert len(u.p.fleet.words("upd")) == 1


def test_installation_unknown_sends_no_new_command(make):
    u = _behind(make)
    u.p.host.reset("update.state").refuse("update.state", "failed", why="exit")
    try:
        u.st.tick("updates.fleet")
    except Exception:                                    # отказ такта — строка журнала планировщика
        pass
    assert u.p.fleet.words("upd") == [], "не узнать занятость — прочитано как «свободен»"


def test_a_gateway_of_another_line_is_not_caught_up(make):
    u = make(Gw(1, version=OLDER, usable=False))
    u.p.gh.add(VERSION)
    u.api.check()
    u.st.tick("updates.fleet")
    assert u.p.fleet.said == []


# ── план ─────────────────────────────────────────────────────────────────────

def test_the_plan_names_the_target_and_the_server_version(make):
    u = _fleet(make, Gw(1))
    u.api.check()
    plan = u.api.plan()
    assert (bare(plan.tag), bare(plan.server), bare(plan.release), plan.settled) == (NEWER, VERSION, VERSION, True)
    assert bare(u.api.release()) == VERSION


def test_the_contract_names_no_version_of_one_role_in_a_release():
    """Каждый выпуск — всему парку: в плане нет ни версии сервера в цели, ни признака «цель меняет шлюзы», у шлюза
    набора — версии агента в выпуске; к чему шлюз ведётся, называют выпуск набора и цель хода."""
    assert {f.name for f in dataclasses.fields(Plan)} == \
        {"release", "tag", "body", "server", "settled", "wait", "expect", "blocked"}
    assert {f.name for f in dataclasses.fields(FleetGw)} == \
        {"slot", "version", "online", "active", "release", "participant", "step"}


@pytest.mark.parametrize("why", ["barrier", "withdrawn", "ceiling"])
def test_a_run_whose_release_turns_out_of_reach_rolls_back_instead_of_committing(make, why):
    """Выпуск хода посреди хода серверу больше недостижим: между сервером и ним непрочитанный выпуск (`barrier`),
    сам он больше не цель (`withdrawn`) — список перечитан, или начатый переезд поставил потолок поколения ниже
    него (`ceiling`). Ход не ставит сервер на промежуточный выпуск и не фиксируется при сервере на прежней версии,
    а откатывается целиком: шлюз возвращается из удержания."""
    u = make(Gw(1))
    for gen, v in enumerate((VERSION, NEWER, NEWEST), start=1):
        u.p.gh.add(v, gen=gen if why == "ceiling" else 1)
    _start(u, NEWEST)
    accept_apply(u.p, NEWEST)
    slot, cmd = _step(u)
    _done(u, slot, cmd, NEWEST)
    u.p.fleet.gws[1].version = NEWEST
    if why == "barrier":
        u.p.gh.add(NEWER + ".1", meta=b"\xff not json")
    elif why == "withdrawn":
        rel, = [r for r in u.p.gh.releases if r["tag_name"] == "v" + NEWEST]
        rel["prerelease"] = True
    else:
        u.p.migration.reset("state").answer("state", MigrationState(stage="running", window=IfName("awg1")))
        u.p.migration.reset("generation").answer("generation", Generation(applied=1, target=3, pending=True, aim=2))
    u.api.check()
    u.st.tick("updates.fleet")
    assert u.p.host.calls_of("update.apply") == [], "сервер встал на выпуск не на пути к выпуску хода"
    run = u.api.run()
    assert run is not None and run.state in ("rolling_back", "rolled_back"), "ход без сервера на выпуске не откачен"
    assert run.reason is not None and (run.reason.why, run.reason.code) == ("server_apply_failed", "changed")
    assert [s for s, _ in u.p.fleet.words("upd_revert")] == [1], "шлюз не возвращён из удержания"
    assert u.p.fleet.words("upd_commit") == [], "удержание шлюза снято фиксацией"


def test_the_server_steps_through_the_minimum_of_the_release(make):
    """Выпуск хода требует минимум выше версии сервера: сервер встаёт ступенью на минимум, а не прыжком на
    выпуск хода."""
    u = make()
    u.p.gh.add(VERSION)
    u.p.gh.add(NEWER)
    u.p.gh.add(NEWEST, requires=NEWER)
    _start(u, NEWEST)
    got = accept_apply(u.p, NEWER)
    u.st.tick("updates.fleet")
    assert [a.archive for a in got] == [archive_of("v" + NEWER)], "сервер перепрыгнул обязательную ступень"
