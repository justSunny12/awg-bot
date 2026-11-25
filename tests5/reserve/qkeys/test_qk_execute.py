"""Исполнитель действий над ключом кворума и чтение ключа: запись `rsv_qkeys` глазами договора."""
from __future__ import annotations

import itertools
import json
import sqlite3

import pytest

from awgbot.agent.reserve.fsm.table import Call
from awgbot.agent.reserve.pair.keys.model import GATEWAY_X0, RESERVE_X, KeysError
from awgbot.agent.reserve.quorum import qk_record
from awgbot.agent.reserve.quorum.model import (EV_QKEYS, QF_MAX, QKEYS_DONE_KEEP, QKeysDone, QKeysDrop, QKeysInfo,
                                               QKeysSync)
from tests5.reserve.pair_keys._make import Rollback, boxes
from tests5.reserve.qkeys._make import KEY, codes, make, watched


@pytest.fixture(autouse=True)
def _journal(caplog):
    yield from watched(caplog)


# ── sync ─────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("role, nodes", [("inviter", ("b", "a2", "a1")), ("acceptor", ("a", "b2", "b1"))])
def test_sync_writes_holders_in_the_order_asked(tmp_path, role, nodes):
    """Цена ошибки: точка записана не тому узлу — держатель получает чужую и ключ не собирается."""
    rig = make(tmp_path, role=role)
    ev = rig.side.execute(QKeysSync(t=2, xs=(RESERVE_X, 2 + GATEWAY_X0, 1 + GATEWAY_X0)), "k1")
    rec = rig.rec()
    assert ev.kind == EV_QKEYS == "effect:qkeys"
    assert ev.body == QKeysDone("sync", True, 1, rec.qf, True)
    assert [(h.node, h.x, h.ok) for h in rec.holders] == [(nodes[0], 1, False), (nodes[1], 3, False),
                                                          (nodes[2], 2, False)]
    assert [x for x, _ in rec.points] == [1, 3, 2]
    assert (rec.t, rec.q_gen, rec.m_gen, rec.old_qf) == (2, 1, rig.keys.gens()[0], ())
    assert rec.qf and rec.box and [k for k, _ in rec.done] == ["k1"]


def test_any_t_points_open_the_key_and_fewer_do_not(tmp_path):
    """Цена ошибки: порог записи не тот, что у многочлена, — ключ открывает меньшинство либо не открывает никто."""
    rig = make(tmp_path)
    rig.sync(1, 2, 3)
    rec, m = rig.rec(), rig.keys.m()
    box = bytes.fromhex(rec.box)
    points = [(x, bytes.fromhex(y)) for x, y in rec.points]

    def opens(some, t=None):
        try:
            return boxes().by_shares(tuple(some), box, t) == m
        except KeysError:
            return False
    assert rec.t == 3 and len(points) == 4
    assert all(opens(c, rec.t) for c in itertools.combinations(points, rec.t))
    assert not any(opens(c) for c in itertools.combinations(points, rec.t - 1))


def test_second_sync_is_a_new_polynomial_and_confirmations_start_over(tmp_path):
    """Цена ошибки: подтверждение прежнего многочлена засчитано новому — голосование включено без точек у держателей."""
    rig = make(tmp_path)
    one = rig.sync(1, 2)
    assert rig.side.ok_in(rig.ok_word())
    rig.snap(1)
    assert [h.ok for h in rig.rec().holders] == [True, True, False]
    two = rig.sync(1, 2)
    rec = rig.rec()
    assert (two.ok, two.q_gen, two.first) == (True, 2, False) and two.qf == rec.qf != one.qf
    assert rec.old_qf == (one.qf,) and not any(h.ok for h in rec.holders)


def test_new_generation_of_m_starts_old_prints_anew(tmp_path):
    """Цена ошибки: отпечаток многочлена прежнего `M` принят за нынешний — ложная отметка «точку отдавали»."""
    rig = make(tmp_path)
    rig.sync(1, 2)
    rig.sync(1, 2)
    rig.renew()
    done = rig.sync(1, 2)
    rec = rig.rec()
    assert rec.old_qf == () and rec.m_gen == rig.keys.gens()[0] == 2 and (done.q_gen, done.first) == (3, False)


def test_old_prints_and_outcomes_are_bounded(tmp_path):
    """Цена ошибки: запись растёт с каждой сменой порога без предела."""
    rig = make(tmp_path)
    prints = [rig.sync(1).qf for _ in range(max(QF_MAX, QKEYS_DONE_KEEP) + 3)]
    rec = rig.rec()
    assert rec.old_qf == tuple(prints[-QF_MAX - 1:-1])
    assert len(rec.done) == QKEYS_DONE_KEEP and rec.done[-1][0] == rig.last_key


@pytest.mark.parametrize("restart", [False, True])
def test_repeated_key_gives_the_same_outcome_and_the_same_record(tmp_path, restart):
    """Цена ошибки: повтор действия движком меняет многочлен — держатели остаются с точками прежнего."""
    rig = make(tmp_path)
    one, raw = rig.sync(1, 2, key="k1"), rig.raw()
    if restart:
        rig.restart()
    assert rig.sync(1, 2, key="k1") == one and rig.raw() == raw
    gone, raw = rig.drop(key="k2"), rig.raw()
    if restart:
        rig.restart()
    assert rig.drop(key="k2") == gone and rig.raw() == raw
    assert rig.sync(1, 2, key="k1") == one and rig.raw() == raw


def test_two_keys_are_two_polynomials(tmp_path):
    rig = make(tmp_path)
    one, two = rig.sync(1, 2, key="k1"), rig.sync(1, 2, key="k2")
    assert (one.q_gen, two.q_gen) == (1, 2) and one.qf != two.qf


@pytest.mark.parametrize("paired, keys", [(False, True), (True, False)])
def test_sync_with_nothing_to_write_closes_with_ok_false(tmp_path, paired, keys):
    """Цена ошибки: без пары или без ключей переезда действие висит в очереди движка и повторяется вечно."""
    rig = make(tmp_path, paired=paired, keys=keys)
    assert rig.sync(1, 2) == QKeysDone("sync", False)
    assert rig.raw() is None and rig.state.writes == 0 and rig.touched() == [] and rig.words() == []


def test_refused_write_is_no_outcome(tmp_path):
    """Цена ошибки: исход отдан, а записи нет — автомат считает многочлен выданным."""
    rig = make(tmp_path)
    rig.state.fail_put = True
    with pytest.raises(sqlite3.OperationalError):
        rig.sync(1, 2)
    assert rig.raw() is None and rig.touched() == [] and rig.words() == []


def test_foreign_action_is_refused_by_the_executor(tmp_path):
    rig = make(tmp_path)
    assert [kind for kind, _ in rig.engine.executors] == [QKeysSync, QKeysDrop]
    run = rig.engine.executors[0][1]
    assert run(QKeysSync(t=2, xs=(RESERVE_X, 2)), "k1").body.ok
    assert run(Call(QKeysDrop()), "k4").body.op == "drop"     # движок отдаёт действие целиком — `Call(op)`
    with pytest.raises(TypeError):
        run(object(), "k2")
    with pytest.raises(TypeError):
        rig.side.execute(object(), "k3")


# ── drop ─────────────────────────────────────────────────────────────────────
def test_drop_keeps_the_record_without_the_polynomial(tmp_path):
    """Цена ошибки: после снятия счёт многочленов идёт заново — держатель с прежним сходит за нынешнего."""
    rig = make(tmp_path)
    one = rig.sync(1, 2)
    assert rig.drop() == QKeysDone("drop", True)
    rec = rig.rec()
    assert (rec.t, rec.qf, rec.box, rec.points, rec.holders) == (0, "", "", (), ())
    assert (rec.m_gen, rec.q_gen, rec.old_qf) == (rig.keys.gens()[0], 1, (one.qf,))
    again = rig.sync(1, 2)
    assert (again.first, again.q_gen) == (True, 2) and rig.rec().old_qf == (one.qf,)


def test_drop_without_a_record_writes_nothing(tmp_path):
    rig = make(tmp_path)
    assert rig.drop() == QKeysDone("drop", True)
    assert rig.raw() is None and rig.state.writes == 0 and rig.touched() == []


# ── после фиксации ───────────────────────────────────────────────────────────
def test_holders_of_both_records_are_touched_once_and_the_word_goes_once(tmp_path):
    """Цена ошибки: снятый держатель не узнаёт о смене и хранит точку; новый — не получает свою."""
    rig = make(tmp_path)
    rig.sync(2, 1)
    assert rig.touched() == [1, 2] and len(rig.words()) == 1
    rig.sync(3, 2)
    assert rig.touched() == [1, 2, 1, 2, 3] and len(rig.words()) == 2
    rig.drop()
    assert rig.touched() == [1, 2, 1, 2, 3, 2, 3] and len(rig.words()) == 3
    assert rig.words()[-1].q_gen is None
    at = rig.clock.moment()
    rig.sync(1)
    assert [h.said_at for h in rig.rec().holders] == [at, at]


def test_failed_touch_of_one_slot_stops_nothing(tmp_path, caplog):
    """Цена ошибки: сбой канала одного шлюза оставляет без многочлена остальных и второй сервер."""
    rig = make(tmp_path)
    rig.broken = {1}
    done = rig.sync(1, 2)
    assert done.ok and rig.touched() == [1, 2] and len(rig.words()) == 1
    assert codes(caplog).count("qkeys_touch") == 1
    assert rig.holder(1 + GATEWAY_X0).said_at is None
    assert rig.holder(2 + GATEWAY_X0).said_at == rig.holder(RESERVE_X).said_at == rig.clock.moment()


@pytest.mark.parametrize("outcome, code", [(False, 0), (RuntimeError("DUMMY"), 1)])
def test_unsent_word_does_not_cancel_the_outcome(tmp_path, caplog, outcome, code):
    rig = make(tmp_path)
    rig.say(outcome)
    done = rig.sync(1, 2)
    assert done.ok and done.q_gen == 1 and rig.touched() == [1, 2]
    assert codes(caplog).count("qkeys_say") == code
    assert rig.holder(RESERVE_X).said_at is None and rig.holder(2).said_at == rig.clock.moment()


def test_repeated_key_touches_and_says_again(tmp_path):
    """Цена ошибки: процесс упал между фиксацией и словом — повтор действия молчит, держатели без многочлена."""
    rig = make(tmp_path)
    rig.sync(1, 2, key="k1")
    rig.restart()
    rig.sync(1, 2, key="k1")
    assert rig.touched() == [1, 2, None] and len(rig.words()) == 2 and rig.words()[0] == rig.words()[1]


def test_journal_names_the_polynomial_by_number_only(tmp_path, caplog):
    rig = make(tmp_path)
    rig.sync(1, 2, key="k1")
    rig.sync(1, 2, key="k1")
    rig.drop()
    assert codes(caplog) == ["qkeys_new", "qkeys_drop"]


# ── чтение ───────────────────────────────────────────────────────────────────
def test_info_is_the_record_without_secrets(tmp_path):
    rig = make(tmp_path)
    assert rig.side.info() is None
    rig.sync(1, 2)
    rec, info = rig.rec(), rig.side.info()
    assert info == QKeysInfo(m_gen=rec.m_gen, t=2, q_gen=1, qf=rec.qf, holders=rec.holders)
    assert not hasattr(info, "points") and not hasattr(info, "box")
    rig.drop()
    assert rig.side.info() is None and rig.raw() is not None


def test_bad_record_reads_as_none_and_sync_starts_over(tmp_path, caplog):
    """Цена ошибки: порченая запись роняет такт кворума на каждом чтении вместо нового многочлена."""
    rig = make(tmp_path)
    rig.sync(1, 2)
    rig.sync(1, 2)
    rig.spoil()
    raw = rig.raw()
    assert [rig.side.info() for _ in range(3)] == [None] * 3 and rig.side.point(1) is None
    assert rig.drop() == QKeysDone("drop", True) and rig.raw() == raw
    assert codes(caplog).count("qkeys_bad") == 1
    done = rig.sync(1, 2)
    rec = rig.rec()
    assert (done.q_gen, done.first) == (1, True) and rec.old_qf == () and len(rec.done) == 1


def test_info_reads_inside_a_foreign_open_transaction(tmp_path):
    """Цена ошибки: снимок фактов автомата виснет на замке либо не видит записи своей же транзакции."""
    rig = make(tmp_path)
    rig.sync(1, 2)
    raw, want = rig.raw(), rig.side.info()
    rig.side.unpaired()
    assert rig.side.info() is None
    with pytest.raises(Rollback):
        with rig.kernel.tx(immediate=True, owner="reserve"):
            rig.state.inner.put(KEY, raw)
            assert rig.side.info() == want
            raise Rollback()
    assert rig.side.info() is None


# ── форма записи ─────────────────────────────────────────────────────────────
def test_record_round_trips_byte_for_byte(tmp_path):
    rig = make(tmp_path)
    rig.sync(1, 2)
    rig.drop()
    rig.sync(1, 2)
    raw = rig.raw()
    assert qk_record.dump(qk_record.load(raw)) == raw and qk_record.load(None) is None
    assert " " not in raw and list(json.loads(raw)) == sorted(json.loads(raw))


@pytest.mark.parametrize("patch", [
    {"zz": 1}, {"t": "2"}, {"t": True}, {"t": 255}, {"q_gen": -1}, {"m_gen": 1.5}, {"qf": "ab" * 9}, {"box": "zz"},
    {"points": [[0, "ab"]]}, {"points": [[2, "ab", "cd"]]}, {"old_qf": [1]}, {"old_qf": ["ab"] * (QF_MAX + 1)},
    {"holders": [{"node": "a1", "x": 2, "ok": 1, "said_at": None}]},
    {"holders": [{"node": "c1", "x": 2, "ok": True, "said_at": None}]},
    {"holders": [{"node": "a1", "x": 2, "ok": True}]},
    {"done": [["k", {"op": "renew", "ok": True, "q_gen": 1, "qf": "", "first": True}]]},
    {"done": [["k", {"op": "sync", "ok": True, "q_gen": 1, "qf": "", "first": True, "zz": 0}]]},
    {"old_qf": None},
])
def test_record_form_is_strict(tmp_path, patch):
    """Цена ошибки: запись незнакомой формы прочитана «как получится» — многочлен с чужими полями."""
    rig = make(tmp_path)
    rig.sync(1, 2)
    body = json.loads(rig.raw())
    secret = body["box"]
    body.update(patch)
    if patch.get("old_qf", 0) is None:
        del body["old_qf"]
    with pytest.raises(qk_record.QkBad) as e:
        qk_record.load(json.dumps(body))
    assert secret not in str(e.value) and "ab" not in str(e.value)
    with pytest.raises(qk_record.QkBad):
        qk_record.load("[")
