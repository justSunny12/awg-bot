"""Что такт набора и слушатель канала читают у слотов: строки слотов собираются один раз на такт и не раньше, чем
понадобились; перечень слотов — один раз на такт и только при записях набора; ответ шлюза в потоке слушателя каналы
не читает; чтение одного шлюза — один канал. Итог ответа шлюза вне такта не несёт слов шлюзам, шага сервера и итога
хода — их ведёт такт по записи.

Цена ошибки: канал слота — вызов службы хоста (`awg show` линка); такт хода со словом читал бы его втрое на каждый
слот, ответ шлюза — под замком набора на каждый слот; слово шлюзу или шаг сервера, решённые вне такта, молча
пропали бы.
"""
from __future__ import annotations

import itertools

import pytest

from awgbot.agent.updates._fleet import order
from awgbot.agent.updates._fleet.common import FAILURES
from awgbot.agent.updates.store import RUN, Store

from ._make import NEWER, VERSION, Gw, accept_apply, moment, upd_ack

JOB = "updates.fleet"


def _count(u, op: str) -> int:
    return len(u.p.fleet.slots.calls_of(op))


def _counts(u) -> tuple[int, int]:
    return _count(u, "channel"), _count(u, "list")


def _delta(u, before: tuple[int, int]) -> tuple[int, int]:
    ch, ls = _counts(u)
    return ch - before[0], ls - before[1]


def _three(make, version: str = VERSION):
    u = make(Gw(1, version=version), Gw(2, version=version), Gw(3, version=version))
    u.p.gh.add(VERSION)
    u.p.gh.add(NEWER)
    return u


def test_a_run_tick_with_a_word_reads_each_channel_once_and_the_list_once(make):
    u = _three(make)
    assert u.api.fleet_start("v" + NEWER)
    before = _counts(u)
    u.st.tick(JOB)
    assert u.p.fleet.order() == [1], "такт хода не дал команду первому шлюзу"
    assert _delta(u, before) == (3, 1), "строки слотов собраны больше одного раза за такт"


@pytest.mark.parametrize("state, kind", [("reverted", "evt_gateway_followed"), ("revert_failed", "evt_gateway_revert_failed")])
def test_a_gateway_answer_outside_a_run_reads_no_channel_and_no_list(make, state, kind):
    u = make(Gw(1), Gw(2), Gw(3))
    Store(u.st.kernel).gw_put(1, {"id": "c1", "run": "", "why": "back", "target": "v" + VERSION,
                                  "prev": "v" + NEWER, "state": "reverting", "pending": "", "at": moment()})
    before = _counts(u)
    upd_ack(u.st, 1, {"id": "c1"}, state, version=VERSION, why={"c": "revert"} if state == "revert_failed" else None)
    assert _delta(u, before) == (0, 0), "ответ шлюза в потоке слушателя читает каналы или перечень слотов"
    (said,) = u.st.events.of(kind)
    assert said.fields["slot"] == {"id": 1, "name": "gw1"} and "label" not in said.fields


def test_a_tick_outside_a_run_with_a_command_in_flight_reads_the_list_once(make):
    u = make(Gw(1))
    u.p.gh.add(VERSION)
    u.api.check()
    u.st.tick(JOB)
    Store(u.st.kernel).gw_put(1, {"id": "c1", "run": "", "why": "back", "target": "v" + VERSION,
                                  "prev": "v" + NEWER, "state": "reverting", "pending": "", "at": moment()})
    before = _counts(u)
    u.st.tick(JOB)
    assert _delta(u, before) == (1, 1), "такт вне хода читает перечень слотов дважды"


def test_a_server_in_the_middle_of_its_step_reads_no_channel(make):
    u = _three(make)
    assert u.api.fleet_start("v" + NEWER)
    u.p.marks.guard(NEWER)
    before = _counts(u)
    u.st.tick(JOB)
    assert _delta(u, before)[0] == 0, "сервер посреди своего шага, а такт читает каналы слотов"


def test_one_gateway_reads_one_channel_and_a_missing_one_is_none(make):
    u = _three(make)
    before = _counts(u)
    got = u.api.gateway(2)
    assert got is not None and got.slot == 2
    assert _delta(u, before)[0] == 1, "чтение одного шлюза читает каналы всех слотов"
    assert u.api.gateway(7) is None


def test_a_refused_server_step_rolls_back_in_the_same_tick_on_rows_read_once_after_it(make):
    u = _three(make, version=NEWER)                       # шлюзы уже на выпуске хода — следующий шаг сервера
    assert u.api.fleet_start("v" + NEWER)
    u.p.host.refuse("update.apply", "failed", why="spawn")
    before = _counts(u)
    u.st.tick(JOB)
    got = u.api.run()
    assert got.state == "rolled_back" and got.reason.why == "server_apply_failed", "откат не тем же тактом"
    assert _delta(u, before)[0] == 6, "после отказа ступени строки слотов не перечитаны или перечитаны не раз"


def test_an_accepted_server_step_reads_each_channel_once(make):
    u = _three(make, version=NEWER)
    assert u.api.fleet_start("v" + NEWER)
    accept_apply(u.p)
    before = _counts(u)
    u.st.tick(JOB)
    assert len(u.p.host.calls_of("update.apply")) == 1
    assert _delta(u, before)[0] == 3, "после принятой ступени строки слотов собраны заново"


def test_a_slot_removed_between_the_list_and_its_channel_gives_no_row(make):
    u = _three(make)
    assert u.api.fleet_start("v" + NEWER)
    fleet = u.p.fleet
    stale = [fleet._slot(g) for g in fleet.gws.values()]
    fleet.slots.reset("list").answer_with("list", lambda: list(stale))
    fleet.slots.reset("get").answer_with("get", lambda slot: next(s for s in stale if int(s.id) == slot))
    fleet.gws.pop(2)                                      # перечень и строка слота прочитаны — канала уже нет
    u.st.tick(JOB)
    assert fleet.order() == [1], "слот, снятый между перечнем и каналом, уронил такт"
    assert u.api.gateway(2) is None
    assert [g.slot for g in u.api.gateways()] == [1, 3]
    (_, c1), = fleet.words("upd")
    upd_ack(u.st, 1, c1, "done", version=NEWER)
    u.st.tick(JOB)
    assert fleet.order() == [1, 3], "ход не пошёл дальше мимо снятого слота"


def test_the_plan_of_a_run_with_nobody_to_wait_for_reads_no_channel(make):
    u = _three(make)
    assert u.api.fleet_start("v" + NEWER)
    u.st.tick(JOB)
    before = _counts(u)
    assert u.api.plan().expect is None
    assert _delta(u, before)[0] == 0, "план хода без ожиданий читает каналы слотов"


def test_a_quiet_tick_without_fleet_records_reads_no_list_and_a_record_of_a_removed_slot_is_dropped(make):
    u = make(Gw(1))
    u.p.gh.add(VERSION)
    u.api.check()
    u.st.tick(JOB)
    store = Store(u.st.kernel)
    assert store.gw_slots() == []
    before = _counts(u)
    u.st.clock.shift(minutes=1)
    u.st.tick(JOB)
    assert _delta(u, before) == (0, 0), "такт без записей набора читает перечень слотов"
    store.gw_put(7, {"id": "c7", "run": "", "state": "done", "target": "v" + VERSION, "at": moment()})
    u.st.clock.shift(minutes=1)
    u.st.tick(JOB)
    assert _delta(u, before)[1] == 1 and store.gw_slots() == [], "запись снятого слота не убрана"


_ANSWERS = ("accepted", "done", "reverted", "revert_failed") + FAILURES
_CONTEXTS = ("running", "rolling_back", "outside", "outside_of_old_run")


def test_an_answer_of_a_gateway_never_carries_words_a_server_step_or_a_final(make):
    """Итог `order.ack` по таблице «ответ × ход / откат / вне хода» несёт только события и пометку слова хода:
    слова шлюзам, шаг сервера и итог хода ведёт такт по записи (иначе их молча отбросил бы `decided`)."""
    u = _three(make)
    u.api.check()
    c = u.api._c
    store = Store(u.st.kernel)
    for state, ctx, slot in itertools.product(_ANSWERS, _CONTEXTS, (1, 3)):
        run_state = {"running": "running", "rolling_back": "rolling_back"}.get(ctx, "done")
        steps = [["gw", 1, "v" + NEWER], ["gw", 3, "v" + NEWER]]
        store.put_dict(RUN, {"id": "r1", "tag": "v" + NEWER, "state": run_state, "steps": steps, "undo": 2,
                             "revert_failed": [], "failed_on": "", "reason": ""})
        mine = ctx in ("running", "rolling_back") or ctx == "outside_of_old_run"
        store.gw_put(slot, {"id": "c1", "run": ("r1" if ctx != "outside_of_old_run" else "r0") if mine else "",
                            "target": "v" + NEWER, "prev": "v" + VERSION, "hold": True,
                            "state": "reverting" if ctx == "rolling_back" else "sent", "at": moment()})
        out = order.ack(c, slot, {"id": "c1", "state": state, "version": NEWER})
        case = (state, ctx, slot)
        assert out is None or not (out.send or out.server or out.final), f"ответ шлюза несёт дело такта: {case}"
        if ctx.startswith("outside") and state in ("reverted", "revert_failed"):
            got = store.gw(slot)
            want = state if state == "reverted" else ""   # ход сменился другим: неудача его отката не хранится
            assert got["state"] == want and not got["hold"], f"ответ на откат вне хода не записан: {case}"
        store.gw_drop(slot)


def test_a_slot_removed_between_the_step_and_the_run_word_leaves_the_name_empty(make):
    u = _three(make)
    assert u.api.fleet_start("v" + NEWER)
    fleet = u.p.fleet

    def channel(slot: int):
        got = fleet._channel(fleet.gws[slot])
        if slot == 3:
            fleet.gws.pop(1, None)                        # строки такта собраны — слот 1 снят до слова хода
        return got
    fleet.slots.reset("channel").answer_with("channel", channel)
    u.st.tick(JOB)
    steps = [e for e in u.st.events.of("evt_softwareUpdate_fleet_progress") if e.variant == "step"]
    assert steps and steps[-1].fields["slot"] == {"id": 1, "name": ""}, "слово хода без пустого имени снятого слота"
