"""Края стороны ключей кворума: чередование потоков, память стороны, повторы, отказы соседей, строгая форма записи."""
from __future__ import annotations

import json
import sqlite3
import threading
from pathlib import Path
from typing import Any, Iterator

import pytest

from awgbot.agent.reserve.pair.keys.model import GATEWAY_X0, RESERVE_X, KeysError
from awgbot.agent.reserve.quorum import qk_record
from awgbot.agent.reserve.quorum.model import QKEYS_RESEND_S, QKeysDone, QKeysState, QKeysSync
from awgbot.agent.wire.gwchan.snapshot import QuoSnap
from tests5.reserve.qkeys._make import Rig, codes, make, watched


@pytest.fixture(autouse=True)
def _journal(caplog: pytest.LogCaptureFixture) -> Iterator[None]:
    yield from watched(caplog)


def _rec(rig: Rig) -> QKeysState:
    rec = rig.rec()
    assert rec is not None
    return rec


def _unpaired(rig: Rig) -> None:
    with rig.kernel.tx(immediate=True, owner="reserve"):
        rig.side.unpaired()


# ── чередование потоков ──────────────────────────────────────────────────────
def _racing_sync(rig: Rig) -> tuple[threading.Thread, list[QKeysDone], threading.Event]:
    """Второй поток просит новый многочлен в тот миг, когда первый прочитал запись под замком записи."""
    done: list[QKeysDone] = []
    freed = threading.Event()

    def other() -> None:
        for _ in range(50):
            try:
                done.append(rig.sync(1, 2, key="other"))
                return
            except sqlite3.OperationalError:             # замка не дождался — после первого потока ещё раз
                freed.wait(5)
    worker = threading.Thread(target=other, daemon=True)
    get = rig.state.get
    fired: list[bool] = []

    def hooked(key: str) -> str | None:
        value = get(key)
        if not fired and rig.kernel.conn().in_transaction:
            fired.append(True)
            worker.start()
            worker.join(0.3)                             # под замком записи второй поток ждёт первого
        return value
    setattr(rig.state, "get", hooked)
    return worker, done, freed


@pytest.mark.parametrize("path", ["ok_in", "gw_snap"])
def test_confirmation_read_before_a_new_polynomial_is_not_written_over_it(tmp_path: Path, path: str) -> None:
    """Цена ошибки: подтверждение, прочитавшее запись до смены многочлена, ложится поверх нового — он подтверждён
    держателем, у которого точка прежнего."""
    rig = make(tmp_path)
    one = rig.sync(1, 2)
    late = rig.ok_word()
    worker, done, freed = _racing_sync(rig)
    if path == "ok_in":
        assert rig.side.ok_in(late) is True
    else:
        rig.side.gw_snap(1, QuoSnap(w="see", since="", g=1, e=1, q=one.q_gen, qf=one.qf, pg=""))
    freed.set()
    worker.join(10)
    assert not worker.is_alive() and [d.q_gen for d in done] == [2], "чтение записи шло без замка записи"
    rec = _rec(rig)
    assert rec.q_gen == 2 and not any(h.ok for h in rec.holders)


def test_reads_do_not_wait_for_the_write_lock(tmp_path: Path) -> None:
    """Цена ошибки: снимок фактов автомата и раздел документа ждут чужой записи и падают по сроку замка."""
    rig = make(tmp_path)
    rig.sync(1, 2)
    held, free = threading.Event(), threading.Event()

    def holder() -> None:
        with rig.kernel.tx(immediate=True, owner="reserve"):
            held.set()
            free.wait(10)
    writer = threading.Thread(target=holder, daemon=True)
    writer.start()
    assert held.wait(10)
    try:
        info, point = rig.side.info(), rig.side.point(1)
    finally:
        free.set()
        writer.join(10)
    assert info is not None and point is not None and info.q_gen == point.q_gen == 1


def test_marks_of_a_polynomial_replaced_meanwhile_are_not_written(tmp_path: Path) -> None:
    """Цена ошибки: отметка «сказано» прежнего многочлена ложится на новый, чьё слово не ушло."""
    rig = make(tmp_path)
    calls: list[int] = []

    def say(word: Any) -> bool:
        calls.append(1)
        if len(calls) == 1:
            rig.sync(1, 2, key="newer")                  # пока слово первого многочлена в пути, просят второй
            return True
        return False
    rig.session.reset("say").answer_with("say", say)
    assert rig.sync(1, 2, key="first").q_gen == 1
    assert _rec(rig).q_gen == 2 and rig.holder(RESERVE_X).said_at is None


# ── исполнитель ──────────────────────────────────────────────────────────────
def test_repeated_key_says_again_at_once_and_keeps_the_first_mark(tmp_path: Path) -> None:
    """Цена ошибки: повтор действия в том же процессе молчит до срока; либо отметка «сказано впервые» уезжает."""
    rig = make(tmp_path)
    rig.sync(1, 2, key="k1")
    at = rig.clock.moment()
    rig.shift(QKEYS_RESEND_S // 2)
    rig.sync(1, 2, key="k1")
    assert len(rig.words()) == 2 and rig.touched() == [1, 2, None]
    assert [h.said_at for h in _rec(rig).holders] == [at] * 3


def test_repeated_key_tells_every_slot_and_marks_the_holders(tmp_path: Path) -> None:
    """Цена ошибки: процесс упал между фиксацией и сменой документа — после повтора шлюз, выбывший из держателей,
    так и держит точку прежнего многочлена: кто держал её до действия, по записи уже не узнать."""
    rig = make(tmp_path)
    rig.sync(1, 2)
    rig.broken = {2, 3}
    rig.sync(2, 3, key="k2")
    assert rig.holder(2 + GATEWAY_X0).said_at is None and rig.holder(3 + GATEWAY_X0).said_at is None
    rig.broken = set()
    rig.restart()
    rig.sync(2, 3, key="k2")
    assert rig.touched()[-1] is None, "смена документа — всем слотам, а не только нынешним держателям"
    assert all(h.said_at is not None for h in _rec(rig).holders)


def test_action_over_a_broken_record_tells_every_slot(tmp_path: Path) -> None:
    rig = make(tmp_path)
    rig.sync(1, 2)
    rig.spoil()
    rig.sync(3)
    assert rig.touched() == [1, 2, None] and _rec(rig).q_gen == 1
    rig.spoil()
    assert rig.drop().ok and rig.touched() == [1, 2, None, None]


def test_word_of_the_drop_is_repeated_until_confirmed(tmp_path: Path) -> None:
    """Цена ошибки: слово без многочлена подтверждено до его выдачи; слово о снятии потерялось — второй сервер
    остаётся с точкой снятого многочлена, а повтора нет: пятёрка слова та же, что подтверждённая раньше."""
    rig = make(tmp_path)
    rig.side.tick()
    assert rig.side.ok_in(rig.ok_word())
    rig.sync(1, 2)
    rig.drop()
    assert [w.q_gen for w in rig.words()] == [None, 1, None]
    rig.side.tick()
    assert len(rig.words()) == 3, "раньше срока повтора нет"
    rig.shift(QKEYS_RESEND_S)
    rig.side.tick()
    assert [w.q_gen for w in rig.words()] == [None, 1, None, None]
    assert rig.side.ok_in(rig.ok_word())
    rig.shift(QKEYS_RESEND_S)
    rig.side.tick()
    assert len(rig.words()) == 4, "подтверждённое слово не повторяется"


def test_lost_word_of_the_drop_goes_with_the_next_tick(tmp_path: Path) -> None:
    rig = make(tmp_path)
    rig.side.tick()
    assert rig.side.ok_in(rig.ok_word())
    rig.sync(1, 2)
    rig.say(False)
    rig.drop()
    rig.say(True)
    before = len(rig.words())
    rig.side.tick()
    assert len(rig.words()) == before + 1 and rig.words()[-1].q_gen is None


def test_mark_of_the_second_server_is_owed_until_written(tmp_path: Path) -> None:
    """Цена ошибки: слово ушло, запись отметки отказала, подтверждение пришло раньше срока повтора — держатель
    подтверждён, а «сказано» не появится никогда."""
    rig = make(tmp_path)
    rig.say(False)
    rig.sync(1, 2)
    rig.say(True)
    before = len(rig.words())
    rig.state.fail_put = True
    with pytest.raises(sqlite3.OperationalError):
        rig.side.tick()
    assert len(rig.words()) == before + 1 and rig.holder(RESERVE_X).said_at is None
    rig.state.fail_put = False
    assert rig.side.ok_in(rig.ok_word())
    rig.side.tick()
    assert rig.holder(RESERVE_X).ok and rig.holder(RESERVE_X).said_at == rig.clock.moment()
    assert len(rig.words()) == before + 1, "отметку ставит долг, а не новое слово"


def test_word_of_the_former_polynomial_is_no_mark_for_the_new_one(tmp_path: Path) -> None:
    rig = make(tmp_path)
    rig.sync(1, 2)
    rig.say(False)
    rig.sync(1, 2, 3)
    rig.side.tick()
    assert _rec(rig).q_gen == 2 and rig.holder(RESERVE_X).said_at is None, "новый многочлен второму серверу не ушёл"


def test_refused_mark_does_not_take_the_outcome_back(tmp_path: Path, caplog: pytest.LogCaptureFixture,
                                                     monkeypatch: pytest.MonkeyPatch) -> None:
    """Цена ошибки: многочлен зафиксирован, документ и слово ушли, а исхода автомат не получил — отказ записи
    отметки «сказано» выдан за отказ действия."""
    rig = make(tmp_path)
    rig.broken = {1}
    put, calls = rig.state.put, []

    def second_refused(key: str, value: str, **kw: Any) -> bool:
        calls.append(key)
        if len(calls) == 2:                              # первая запись — многочлен, вторая — отметки
            raise sqlite3.OperationalError("DUMMY")
        return put(key, value, **kw)
    monkeypatch.setattr(rig.state, "put", second_refused)
    done = rig.sync(1, 2)
    assert done.ok and done.q_gen == 1 and codes(caplog).count("qkeys_said") == 1
    assert all(h.said_at is None for h in _rec(rig).holders)
    rig.side.tick()
    assert rig.holder(RESERVE_X).said_at is not None and rig.holder(2 + GATEWAY_X0).said_at is not None
    assert rig.holder(1 + GATEWAY_X0).said_at is None, "слоту со сбоем смена документа не сказана"


def test_record_with_a_said_mark_that_is_no_moment_is_refused(tmp_path: Path) -> None:
    rig = make(tmp_path)
    rig.sync(1, 2)
    body = json.loads(rig.raw() or "")
    assert body["holders"][0]["said_at"]
    body["holders"][0]["said_at"] = "DUMMY"
    with pytest.raises(qk_record.QkBad):
        qk_record.load(json.dumps(body))


@pytest.mark.parametrize("said", ["2026-11-05", "2026-11-05T14:05:00", "20261105T140500+0300"],
                         ids=["date_only", "without_zone", "compact"])
def test_record_with_a_said_mark_out_of_the_one_moment_form_is_refused(tmp_path: Path, said: str) -> None:
    rig = make(tmp_path)
    rig.sync(1, 2)
    body = json.loads(rig.raw() or "")
    assert body["holders"][0]["said_at"]
    body["holders"][0]["said_at"] = said
    with pytest.raises(qk_record.QkBad) as e:
        qk_record.load(json.dumps(body))
    assert e.value.field == "holders"


def test_record_with_a_said_mark_written_from_the_clock_is_accepted(tmp_path: Path) -> None:
    rig = make(tmp_path)
    rig.sync(1, 2)
    body = json.loads(rig.raw() or "")
    assert body["holders"][0]["said_at"] == rig.clock.moment()
    rec = qk_record.load(rig.raw())
    assert rec is not None and rec.holders[0].said_at == rig.clock.moment()
    assert qk_record.load(qk_record.dump(rec)) == rec


def test_drop_says_the_word_even_when_the_same_word_was_confirmed_before(tmp_path: Path) -> None:
    """Цена ошибки: слово без многочлена подтверждено до его выдачи — после снятия второй сервер о нём не узнаёт."""
    rig = make(tmp_path)
    rig.side.tick()
    assert rig.side.ok_in(rig.ok_word())
    rig.sync(1, 2)
    rig.drop()
    assert [w.q_gen for w in rig.words()] == [None, 1, None]


def test_sync_closed_with_ok_false_touches_nobody(tmp_path: Path) -> None:
    rig = make(tmp_path)
    rig.sync(1, 2)
    raw = rig.raw()
    rig.unpair()
    assert rig.sync(1, 2) == QKeysDone("sync", False)
    assert rig.raw() == raw and rig.touched() == [1, 2] and len(rig.words()) == 1


def test_drop_of_nothing_is_not_journaled(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    rig = make(tmp_path)
    rig.sync(1, 2)
    rig.drop()
    rig.drop()
    assert codes(caplog).count("qkeys_drop") == 1


def test_other_refusal_of_the_keys_is_no_outcome(tmp_path: Path) -> None:
    """Цена ошибки: сбой ключей пары закрыт исходом «писать нечего» — многочлена нет, а действие не повторится."""
    rig = make(tmp_path)

    def refuse(xs: tuple[int, ...], t: int) -> None:
        raise KeysError("link")
    rig.keys.shares = refuse
    with pytest.raises(KeysError):
        rig.sync(1, 2)
    assert rig.raw() is None and rig.state.writes == 0 and rig.touched() == [] and rig.words() == []


def test_word_carries_the_point_of_the_second_server_wherever_it_stands(tmp_path: Path) -> None:
    """Цена ошибки: второму серверу уходит точка шлюза — две одинаковые точки ключ не собирают."""
    rig = make(tmp_path)
    rig.execute(QKeysSync(t=2, xs=(2 + GATEWAY_X0, RESERVE_X, 1 + GATEWAY_X0)))
    rec = _rec(rig)
    (word,) = rig.words()
    assert word.q_gen == 1 and word.y == dict(rec.points)[RESERVE_X] != rec.points[0][1]


# ── подтверждения ────────────────────────────────────────────────────────────
def test_confirmation_while_the_keys_refuse_confirms_nothing(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    rig = make(tmp_path)
    rig.sync(1, 2)
    word, raw = rig.ok_word(), rig.raw()
    rig.keys.box_error = True
    assert rig.side.ok_in(word) is True
    assert rig.raw() == raw and codes(caplog).count("qkeys_ok_foreign") == 1


def test_snapshot_of_slot_zero_is_not_the_second_server(tmp_path: Path) -> None:
    """Цена ошибки: снимок с нулевым слотом подтверждает точку второго сервера."""
    rig = make(tmp_path)
    rig.sync(1, 2)
    raw = rig.raw()
    rig.snap(0)
    assert rig.raw() == raw and not rig.holder(RESERVE_X).ok


def test_foreign_given_prints_are_told_a_bounded_number_of_times(tmp_path: Path,
                                                                 caplog: pytest.LogCaptureFixture) -> None:
    """Цена ошибки: шлюз с перебором отпечатков растит память процесса и журнал без предела."""
    rig = make(tmp_path)
    rig.sync(1, 2)
    for i in range(300):
        rig.snap(1, pg=f"{i:016x}")
    assert 1 <= codes(caplog).count("qkeys_pg_foreign") < 300 and rig.keys.marked() is None


def test_standing_mark_is_not_put_again(tmp_path: Path) -> None:
    rig = make(tmp_path)
    done = rig.sync(1, 2)
    mark, calls = rig.keys.inner.mark, []

    def counted(by: str, why: str) -> bool:
        calls.append(by)
        return bool(mark(by, why))
    rig.keys.mark = counted
    rig.snap(1, pg=done.qf)
    rig.snap(2, pg=done.qf)
    assert calls == ["share"] and rig.keys.marked() is not None


def test_refused_mark_does_not_break_the_snapshot_and_is_retried(tmp_path: Path,
                                                                 caplog: pytest.LogCaptureFixture) -> None:
    """Цена ошибки: отказ отметки роняет приём снимка шлюза — подтверждение его точки теряется."""
    rig = make(tmp_path)
    done = rig.sync(1, 2)

    def refuse(by: str, why: str) -> bool:
        raise KeysError("link")
    rig.keys.mark = refuse
    before = len(codes(caplog))
    rig.snap(1, pg=done.qf)
    assert rig.keys.marked() is None and len(codes(caplog)) == before + 1 and rig.holder(1 + GATEWAY_X0).ok
    del rig.keys.mark
    rig.snap(1, pg=done.qf)
    assert rig.keys.marked() is not None


# ── память стороны ───────────────────────────────────────────────────────────
def test_say_failure_is_journaled_once_per_episode(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    rig = make(tmp_path)
    rig.say(RuntimeError("DUMMY"))
    rig.side.tick()
    rig.side.tick()
    assert codes(caplog).count("qkeys_say") == 1
    rig.say(True)
    rig.side.tick()
    rig.say(RuntimeError("DUMMY"))
    rig.shift(QKEYS_RESEND_S)
    rig.side.tick()
    assert codes(caplog).count("qkeys_say") == 2 and len(rig.words()) == 4


def test_unpaired_forgets_what_the_side_has_told(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    """Цена ошибки: новая пара наследует сроки и молчание прежней — её сбой не виден, касание шлюза ждёт срока."""
    rig = make(tmp_path)
    rig.broken = {1}
    rig.say(RuntimeError("DUMMY"))
    rig.sync(1)
    rig.snap(2, pg="00" * 8)
    rig.side.tick()
    assert rig.touched() == [1, 1]
    _unpaired(rig)
    rig.sync(1)
    rig.snap(2, pg="00" * 8)
    rig.side.tick()
    assert rig.touched() == [1, 1, 1, 1]
    assert codes(caplog).count("qkeys_say") == 2 and codes(caplog).count("qkeys_pg_foreign") == 2


def test_tick_without_a_pair_forgets_the_confirmation(tmp_path: Path) -> None:
    """Цена ошибки: подтверждение второго сервера прежней пары останавливает слово новой."""
    rig = make(tmp_path)
    rig.side.tick()
    assert rig.side.ok_in(rig.ok_word())
    rig.unpair()
    rig.side.tick()
    rig.pair()
    rig.side.tick()
    assert len(rig.words()) == 2 and rig.state.writes == 0


# ── запись не по форме ───────────────────────────────────────────────────────
def test_bad_record_breaks_no_path(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    """Цена ошибки: порченая запись роняет поток сессии, канал слота или такт кворума."""
    rig = make(tmp_path)
    rig.sync(1, 2)
    word = rig.ok_word()
    rig.spoil()
    raw = rig.raw()
    assert rig.side.ok_in(word) is True
    rig.side.gw_snap(1, QuoSnap(w="see", since="", g=1, e=1, q=1, qf="", pg="00" * 8))
    rig.side.tick()
    assert rig.raw() == raw and rig.keys.marked() is None and rig.words()[-1].q_gen is None
    assert codes(caplog).count("qkeys_bad") == 1 and codes(caplog).count("qkeys_ok_foreign") == 1
    _unpaired(rig)
    assert rig.raw() is None
    rig.sync(1, 2)
    rig.spoil()
    rig.unpair()
    rig.side.tick()
    assert rig.raw() is None


@pytest.mark.parametrize("patch", [
    {"old_qf": "abcd"}, {"done": {}}, {"points": [[2, "zz"]]},
    {"holders": [{"node": "a1", "x": 2, "ok": True, "said_at": 5}]},
    {"holders": [{"node": "a1", "x": 2, "ok": True, "said_at": ""}]},
    {"holders": [{"node": "a1", "x": 0, "ok": True, "said_at": None}]},
    {"holders": [{"node": "a1", "x": 255, "ok": True, "said_at": None}]},
    {"t": 0},
    {"points": [[1, "ab" * 16]]},
])
def test_record_of_a_wrong_kind_is_refused(tmp_path: Path, patch: dict[str, object]) -> None:
    rig = make(tmp_path)
    rig.sync(1, 2)
    body = json.loads(rig.raw() or "")
    body.update(patch)
    with pytest.raises(qk_record.QkBad):
        qk_record.load(json.dumps(body))


def test_record_accepts_the_limits_of_its_types(tmp_path: Path) -> None:
    """Цена ошибки: запись с наибольшим допустимым `x` или порогом читается как порченая — многочлен теряется."""
    rig = make(tmp_path)
    rig.sync(1, 2)
    body = json.loads(rig.raw() or "")
    body.update({"t": 254, "points": [[254, "ab"]],
                 "holders": [{"node": "a1", "x": 254, "ok": False, "said_at": None}]})
    rec = qk_record.load(json.dumps(body))
    assert rec is not None and (rec.t, rec.points[0][0], rec.holders[0].x) == (254, 254, 254)
