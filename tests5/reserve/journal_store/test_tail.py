"""Хвост старой эпохи: отложенный хвост при уходе права (`tail_held`, `tail_rows`), шаг готовности хвоста по точке и
границе (`tail_finalize`), снятие хвоста (`tail_drop`), возврат отложенных ключей (`keys_restore`), сторож хвоста при
уступке и возврате записи (`TailClash`, `rearm(finalize_at=…)`).

Цена ошибки: свои неподтверждённые решения, потерянные при уходе в следование, — правки администратора перед
переездом пропадают молча; хвост, откаченный не той транзакцией, что шаг автомата, — откат есть, а хвоста к отправке
нет (или наоборот); событие, которое держатель уже имеет, отправленное хвостом, — спор с самим собой; решение бывшей
основы после открытия резерва аварийным кодом, отправленное держателю, — «позднее решение главнее» перетирает данные
резерва вопреки правилу; решение до границы, отброшенное, — правка, сделанная ещё основой, теряется; момент, который
не разобрался, принятый за «раньше», — граница обходится порчей строки; применённое, опущенное ниже, — события
держателя применяются второй раз; ключ вставленного устройства, не отложенный, — устройство возвращается без ключа и
его конфиг не работает; уступка эпохи поверх неперенесённого хвоста — решения гостя пропадают.
"""
from __future__ import annotations

import json

import pytest

from awgbot.agent.reserve.journal.store.model import JrnEvent, Rearmed, TailClash, TailCut
from awgbot.proto.types import Moment

from ._make import Jst, holding
from ._make2 import make2, stamp_at, table, when

CUT = Moment("2026-06-01T00:00:00+00:00")
PAST = Moment("2000-01-01T00:00:00+00:00")


@pytest.fixture
def m(tmp_path) -> Jst:
    return make2(tmp_path, "main")


@pytest.fixture
def g(tmp_path) -> Jst:
    return make2(tmp_path, "guest", guest=True)


def _decide(j: Jst, *names: str) -> None:
    for name in names:
        j.write("INSERT INTO toy_dec (name) VALUES (?)", (name,))


def _yield(j: Jst, *, fork: int | None = 0) -> None:
    with j.tx() as cur:
        j.store.pass_(cur, holder="peer", role="following", why="crash", fork=fork)


def _finalize(j: Jst, fork: int, cut: Moment | None = None) -> TailCut:
    with j.tx() as cur:
        return j.store.tail_finalize(cur, fork=fork, cut=cut, e=7)


def _nums(evs: tuple[JrnEvent, ...]) -> list[int]:
    return [ev.i for ev in evs]


def _names(j: Jst) -> list[str]:
    return [r[1] for r in table(j, "toy_dec")]


# ── отложенный хвост ─────────────────────────────────────────────────────────

def test_own_unconfirmed_events_are_held_with_their_numbers_and_stay_in_the_base(m):
    holding(m)
    _decide(m, "a", "b", "c")
    m.store.acked_put(1)
    assert m.store.tail_held() is False, "хвост до ухода права"
    _yield(m, fork=1)
    assert m.store.tail_held() is True
    assert _nums(m.store.tail_rows(("hold",))) == [2, 3], "отложены не свои неподтверждённые под теми же номерами"
    assert m.store.tail_rows() == (), "отложенный хвост — уже к отправке"
    assert _names(m) == ["a", "b", "c"], "отложенный хвост откатился до точки расхождения"


def test_passing_with_everything_confirmed_holds_nothing(m):
    holding(m)
    _decide(m, "a")
    m.store.acked_put(m.store.last_i())
    _yield(m)
    assert m.store.tail_held() is False and m.store.tail_rows(("hold", "wait")) == ()


# ── tail_finalize: точка ─────────────────────────────────────────────────────

def test_finalize_keeps_what_the_holder_has_and_rolls_back_the_rest_to_send(m):
    holding(m)
    _decide(m, "a", "b", "c")
    _yield(m)
    got = _finalize(m, 1)
    assert got == TailCut(known=1, sent=2, dropped=0), got
    assert _names(m) == ["a"], "база не на точке расхождения"
    assert _nums(m.store.tail_rows(("wait",))) == [2, 3], "к отправке не события после точки"
    assert m.store.tail_rows(("hold",)) == () and m.store.tail_held() is False
    assert m.meta().applied == 1, "применённое не поднято до точки"


def test_the_rollback_undoes_inserts_updates_and_deletes_in_reverse(m):
    m.write("INSERT INTO toy_dec (id, name) VALUES (9, 'keep')")   # до захвата: у держателя тоже есть
    holding(m)
    m.write("INSERT INTO toy_dec (id, name) VALUES (1, 'a')")
    m.write("UPDATE toy_dec SET name = 'b' WHERE id = 1")
    m.write("UPDATE toy_dec SET name = 'kept?' WHERE id = 9")
    m.write("DELETE FROM toy_dec WHERE id = 9")
    _yield(m)
    got = _finalize(m, 0)
    assert got.sent == 4, got
    assert table(m, "toy_dec") == [(9, "keep")], "откат хвоста не вернул базу к точке"


def test_finalize_rolled_back_with_the_callers_transaction_leaves_the_tail_held(m):
    holding(m)
    _decide(m, "a", "b")
    _yield(m)
    before = m.meta(), m.store.tail_rows(("hold",)), _names(m)
    with pytest.raises(RuntimeError):
        with m.tx() as cur:
            m.store.tail_finalize(cur, fork=0, cut=CUT, e=7)
            raise RuntimeError("шаг автомата сорвался")
    assert (m.meta(), m.store.tail_rows(("hold",)), _names(m)) == before, "шаг готовности хвоста пережил откат"
    assert m.store.tail_held() is True and m.store.tail_rows(("wait",)) == ()


def test_the_applied_is_raised_to_the_point_and_never_lowered(m):
    holding(m)
    _decide(m, "a", "b", "c")
    _yield(m, fork=None)                                  # точка — последний выданный: применённое 3
    assert m.meta().applied == 3, "условие: применённое по точку"
    _finalize(m, 1)
    assert m.meta().applied == 3, "применённое опустилось до точки шага готовности"


def test_a_second_finalize_changes_nothing_and_answers_nothing_done(m):
    holding(m)
    _decide(m, "a", "b")
    _yield(m)
    _finalize(m, 0)
    before = m.meta(), m.store.tail_rows(("wait",)), _names(m)
    assert _finalize(m, 0) == TailCut(known=0, sent=0, dropped=0), "повтор шага готовности что-то сделал"
    assert (m.meta(), m.store.tail_rows(("wait",)), _names(m)) == before, "повтор шага готовности изменил хвост"


# ── tail_finalize: граница cut ───────────────────────────────────────────────

def test_without_a_cut_everything_after_the_point_goes_to_send(m):
    holding(m)
    _decide(m, "a", "b")
    own = m.events()
    _yield(m)
    got = _finalize(m, 0, None)
    assert got == TailCut(known=0, sent=2, dropped=0), got
    sent = m.store.tail_rows(("wait",))
    assert [(ev.i, ev.t, ev.op, json.loads(ev.k)) for ev in sent] == \
        [(ev.i, ev.t, ev.op, json.loads(ev.k)) for ev in own], "к отправке не свои события хвоста"
    assert m.meta().dropped_n == 0


def test_events_not_earlier_than_the_cut_are_dropped_whole_and_counted(m):
    """Граница — момент первого события: все события хвоста «не раньше» её."""
    holding(m)
    _decide(m, "a", "b", "c")
    first_at = m.events()[0].at
    _yield(m)
    got = _finalize(m, 0, Moment(first_at))
    assert got == TailCut(known=0, sent=0, dropped=3), got
    assert m.store.tail_rows(("wait",)) == (), "решения после границы поедут держателю"
    assert _names(m) == [], "отброшенные решения остались в базе бывшей основы"
    meta = m.meta()
    assert (meta.dropped_e, meta.dropped_n) == (7, 3), "число отброшенных не записано под эпохой гостя"


def test_events_earlier_than_the_cut_go_to_send(m):
    holding(m)
    _decide(m, "a", "b")
    last_at = when(m.events()[-1].at)
    _yield(m)
    cut = Moment(last_at.replace(year=last_at.year + 1).isoformat())
    got = _finalize(m, 0, cut)
    assert got == TailCut(known=0, sent=2, dropped=0), got
    assert m.meta().dropped_n == 0


def test_the_cut_splits_by_moment_and_an_uncomparable_moment_is_dropped(m):
    holding(m)
    _decide(m, "before", "after", "same", "nozone", "garbage")
    for i, at in zip(range(1, 6), ("2026-01-01T00:00:00+00:00",          # раньше границы
                                    "2026-12-01T00:00:00+00:00",         # позже
                                    "2026-06-01T03:00:00+03:00",         # тот же момент другим поясом
                                    "2026-01-01T00:00:00",               # без пояса — не сравнить
                                    "not a moment")):                    # не разобралось — не сравнить
        stamp_at(m, i, at)
    _yield(m)
    got = _finalize(m, 0, CUT)
    assert got == TailCut(known=0, sent=1, dropped=4), got
    assert _nums(m.store.tail_rows(("wait",))) == [1], "к отправке не только решение до границы"
    assert m.meta().dropped_n == 4


def test_without_a_cut_an_uncomparable_moment_is_still_sent(m):
    holding(m)
    _decide(m, "a")
    stamp_at(m, 1, "not a moment")
    _yield(m)
    assert _finalize(m, 0, None) == TailCut(known=0, sent=1, dropped=0)


def test_counter_operations_are_not_split_by_the_cut(m):
    holding(m)
    _decide(m, "a")
    with m.tx() as cur:
        m.store.counter_op(cur, "month", {"month": "2026-11"})
    _yield(m)
    got = _finalize(m, 0, PAST)
    assert got == TailCut(known=0, sent=1, dropped=1), got
    assert [ev.op for ev in m.store.tail_rows(("wait",))] == ["month"], "операция над счётчиками поделена границей"


def _drop_one(m: Jst, name: str, e: int) -> None:
    """Держатель снова здесь, решение, уход права без точки; шаг готовности по точке перед ним с границей в прошлом —
    решение отброшено под эпохой гостя `e`."""
    with m.tx() as cur:
        m.store.pass_(cur, holder="self", role="holder", why="test")
    _decide(m, name)
    _yield(m, fork=None)
    with m.tx() as cur:
        m.store.tail_finalize(cur, fork=m.store.last_i() - 1, cut=PAST, e=e)


def test_the_dropped_count_adds_up_under_one_guest_epoch_and_starts_anew_under_another(m):
    """`e` — эпоха гостя, которую называет вызывающий: хранилище её ни с чем не сверяет, только копит счёт под ней."""
    holding(m)
    _decide(m, "a")
    _yield(m)
    with m.tx() as cur:
        m.store.tail_finalize(cur, fork=0, cut=PAST, e=9)
    assert (m.meta().dropped_e, m.meta().dropped_n) == (9, 1)
    _drop_one(m, "b", 9)
    assert (m.meta().dropped_e, m.meta().dropped_n) == (9, 2), "счёт под той же эпохой гостя не копится"
    _drop_one(m, "c", 11)
    assert (m.meta().dropped_e, m.meta().dropped_n) == (11, 1), "счёт под новой эпохой гостя не начат заново"


def test_the_dropped_count_rolls_back_with_the_callers_transaction(m):
    holding(m)
    _decide(m, "a")
    _yield(m)
    with pytest.raises(RuntimeError):
        with m.tx() as cur:
            m.store.tail_finalize(cur, fork=0, cut=PAST, e=7)
            raise RuntimeError("шаг автомата сорвался")
    assert (m.meta().dropped_e, m.meta().dropped_n) == (0, 0), "число отброшенных пережило откат"


# ── отложенные ключи ─────────────────────────────────────────────────────────

def _device_back_without_key(m: Jst, device: int = 4) -> None:
    """Держатель вернул устройство событием без закрытого ключа — под своим номером (у держателя номер бывает
    другим: устройство узнаётся по открытому ключу)."""
    e = m.meta().epoch
    m.store.apply([JrnEvent(i=1, e=e, t="devices", op="I", k=json.dumps({"id": device}),
                            c='{"name": "dev", "public_key": "DUMMY-PUB-1", "private_key": ""}',
                            at="2026-11-19T10:00:00+00:00")],
                  from_guest=True)


def test_the_key_of_a_rolled_back_device_comes_back_once_the_holder_returns_it(m):
    holding(m)
    m.write("INSERT INTO devices (id, name, public_key, private_key) VALUES (1, 'dev', 'DUMMY-PUB-1', 'DUMMY-K1')")
    _yield(m)
    assert _finalize(m, 0, None).sent == 1
    assert table(m, "devices") == [], "условие: вставка откачена"
    _device_back_without_key(m)
    assert m.store.keys_restore() == 1
    assert table(m, "devices") == [(4, "dev", "DUMMY-PUB-1", "DUMMY-K1")], "ключ устройства не вернулся на место"
    assert m.store.keys_restore() == 0, "ключ вернулся второй раз"


def test_the_key_of_a_device_dropped_by_the_cut_is_not_kept(m):
    holding(m)
    m.write("INSERT INTO devices (id, name, public_key, private_key) VALUES (1, 'dev', 'DUMMY-PUB-1', 'DUMMY-K1')")
    _yield(m)
    assert _finalize(m, 0, PAST).dropped == 1
    _device_back_without_key(m)
    assert m.store.keys_restore() == 0, "ключ решения после границы вернулся"
    assert table(m, "devices") == [(4, "dev", "DUMMY-PUB-1", "")]


# ── tail_drop ────────────────────────────────────────────────────────────────

def test_tail_drop_takes_only_the_named_state_and_numbers(m):
    holding(m)
    _decide(m, "a", "b", "c")
    _yield(m)
    _finalize(m, 0)
    assert m.store.tail_drop(None, "hold") == 0, "снят хвост состояния, которого нет"
    assert _nums(m.store.tail_rows(("wait",))) == [1, 2, 3], "снятие другого состояния задело хвост к отправке"
    assert m.store.tail_drop(None, "wait", [2]) == 1
    assert _nums(m.store.tail_rows(("wait",))) == [1, 3]
    assert m.store.tail_drop(None, "wait") == 2
    assert m.store.tail_rows(("wait",)) == ()


def test_tail_drop_rolls_back_with_the_callers_transaction(m):
    holding(m)
    _decide(m, "a", "b")
    _yield(m)
    _finalize(m, 0)
    with pytest.raises(RuntimeError):
        with m.tx() as cur:
            assert m.store.tail_drop(cur, "wait") == 2
            raise RuntimeError("перенос сорвался")
    assert _nums(m.store.tail_rows(("wait",))) == [1, 2], "снятие хвоста пережило откат переноса"


# ── сторож хвоста ────────────────────────────────────────────────────────────

def test_a_wait_clash_changes_neither_the_tail_nor_the_events(g):
    holding(g)
    _decide(g, "a", "b")
    _yield(g)
    _finalize(g, 0)
    with g.tx() as cur:
        g.store.rearm(cur, why="button")
    _decide(g, "c")
    before = g.meta(), g.store.tail_rows(("wait",)), g.events(), _names(g)
    with pytest.raises(TailClash) as e:
        with g.tx() as cur:
            g.store.pass_(cur, holder="peer", role="following", why="yield")
    assert e.value.why == "wait_clash"
    assert (g.meta(), g.store.tail_rows(("wait",)), g.events(), _names(g)) == before, "сорвавшаяся уступка что-то сменила"


def test_rearm_over_a_tail_held_up_to_the_point_is_not_after_fork(g):
    """Без точки хвост лежит по точку: возврат записи до шага готовности хвоста — отказ."""
    holding(g)
    _decide(g, "a", "b")
    _yield(g, fork=None)
    before = g.meta(), g.store.tail_rows(("hold",))
    with pytest.raises(TailClash) as e:
        with g.tx() as cur:
            g.store.rearm(cur, why="button")
    assert e.value.why == "not_after_fork"
    assert (g.meta(), g.store.tail_rows(("hold",))) == before


def test_rearm_with_finalize_at_rolls_the_held_tail_back_to_send_and_holds_the_next_epoch(g):
    holding(g)
    _decide(g, "a", "b")
    _yield(g)
    e = g.meta().epoch
    with g.tx() as cur:
        got = g.store.rearm(cur, why="button", finalize_at=0)
    assert isinstance(got, Rearmed) and got.finalized == 2, got
    assert _nums(g.store.tail_rows(("wait",))) == [1, 2], "откаченный хвост не к отправке"
    assert _names(g) == [], "хвост по точку не откачен в базе"
    meta = g.meta()
    assert got.meta == meta and (meta.epoch, meta.holder, meta.role) == (e + 1, "self", "holder"), meta
