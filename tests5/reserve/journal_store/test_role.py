"""Смена роли журнала в транзакции вызывающего: `pass_`, `adopt`, `hand_over`, `lift`, `follow_epoch`, `repoint`,
`fence`, `unfence`, `rearm`, `aside`.

Цена ошибки: смена роли, пережившая откат перехода автомата, — строка автомата говорит «держатель», строка эпохи —
«следую», и право записи у двух баз сразу либо ни у одной; повтор того же перехода поднимает эпоху ещё раз — вторая
сторона отвергает события «эпоха не та»; свои неподтверждённые решения при уходе в следование теряются — правки
администратора, сделанные перед переездом, пропадают молча; ограждение, снятое по одной причине из двух, снова
пускает запись, пока кворум ещё против; после фиксации база остаётся под `synchronous = FULL` — каждый опрос трафика
стоит fsync.
"""
from __future__ import annotations

import pytest

from awgbot.agent.kernel.errors import WriteHeld
from awgbot.agent.reserve.journal.store.model import Rearmed, TailClash

from ._make import Jst, following, holding, sync_level


def _decide(j: Jst, *names: str) -> None:
    for name in names:
        j.write("INSERT INTO toy_dec (name) VALUES (?)", (name,))


# ── pass_ ────────────────────────────────────────────────────────────────────

def test_passing_to_the_peer_bumps_the_epoch_and_follows(main):
    holding(main)
    before = main.meta()
    with main.tx() as cur:
        got = main.store.pass_(cur, holder="peer", role="following", why="moved", fork=0)
    m = main.meta()
    assert got == m, "ответ — строка эпохи после перехода"
    assert (m.epoch, m.holder, m.role, m.why) == (before.epoch + 1, "peer", "following", "moved"), m
    assert m.changed_at is not None


def test_pass_takes_at_least_the_named_epoch(main):
    holding(main)
    e = main.meta().epoch
    with main.tx() as cur:
        main.store.pass_(cur, holder="peer", role="following", why="moved", epoch=e + 10)
    assert main.meta().epoch == e + 10, "эпоха меньше названной"
    with main.tx() as cur:
        main.store.pass_(cur, holder="self", role="holder", why="home", epoch=1)
    assert main.meta().epoch == e + 11, "названная эпоха меньше моей опустила приращение"


def test_pass_without_fork_points_at_the_last_issued_number_and_applied_follows_the_point(main):
    holding(main)
    _decide(main, "a", "b")
    main.store.acked_put(main.store.last_i())
    last = main.store.last_i()
    with main.tx() as cur:
        m = main.store.pass_(cur, holder="peer", role="following", why="moved")
    assert m is not None and (m.fork, m.applied) == (last, last), m


def test_pass_with_a_fork_puts_the_point_and_the_applied_there(main):
    holding(main)
    with main.tx() as cur:
        m = main.store.pass_(cur, holder="peer", role="following", why="moved", fork=0)
    assert m is not None and (m.fork, m.applied) == (0, 0), m


def test_passing_the_same_way_twice_is_none_and_one_epoch(main):
    """Повтор того же факта (слово пришло дважды) не поднимает эпоху второй раз."""
    holding(main)
    with main.tx() as cur:
        assert main.store.pass_(cur, holder="peer", role="following", why="moved") is not None
    m = main.meta()
    with main.tx() as cur:
        assert main.store.pass_(cur, holder="peer", role="following", why="again") is None
    assert main.meta() == m, "повтор изменил строку эпохи"


def test_holding_already_is_none(main):
    holding(main)
    m = main.meta()
    with main.tx() as cur:
        assert main.store.pass_(cur, holder="self", role="holder", why="home") is None
    assert main.meta() == m


def test_own_unconfirmed_events_leave_the_journal_when_following_a_foreign_holder(main):
    """События держателя лягут под теми же номерами: свои неподтверждённые — в отложенный хвост, а не в отправку."""
    holding(main)
    _decide(main, "a", "b", "c")
    last = main.store.last_i()
    with main.tx() as cur:
        main.store.pass_(cur, holder="peer", role="following", why="moved", fork=0)
    assert main.events() == (), "свои неподтверждённые остались в журнале к отправке"
    assert main.store.last_i() == last, "уход в следование потерял выданные номера"
    assert [r[1] for r in main.rows("toy_dec")] == ["a", "b", "c"], "решения в базе пропали до точки расхождения"


def test_keep_own_leaves_own_events_in_the_journal(main):
    """Возврат: основа ждёт свои события и применит их — они остаются в базе."""
    holding(main)
    _decide(main, "a", "b")
    want = main.events()
    with main.tx() as cur:
        main.store.pass_(cur, holder="peer", role="following", why="back", fork=0, keep_own=True)
    assert main.events() == want, "keep_own снял свои события"


# ── adopt ────────────────────────────────────────────────────────────────────

def test_adopting_a_larger_foreign_epoch_takes_it_without_a_bump(main):
    holding(main)
    e = main.meta().epoch
    with main.tx() as cur:
        m = main.store.adopt(cur, e + 5, why="jstale")
    assert m is not None and (m.epoch, m.holder, m.role) == (e + 5, "peer", "following"), m


def test_adopting_an_equal_epoch_while_holding_here_follows(main):
    """Два писателя под одним номером эпохи недопустимы: равная при держателе здесь — тоже уступка."""
    holding(main)
    e = main.meta().epoch
    with main.tx() as cur:
        m = main.store.adopt(cur, e, why="probe")
    assert m is not None and (m.epoch, m.holder, m.role) == (e, "peer", "following"), m


def test_adopting_a_smaller_epoch_or_the_one_followed_is_none(main):
    holding(main)
    e = main.meta().epoch
    with main.tx() as cur:
        main.store.adopt(cur, e + 3, why="st")
    m = main.meta()
    with main.tx() as cur:
        assert main.store.adopt(cur, e + 3, why="st") is None, "повтор той же эпохи — снова переход"
        assert main.store.adopt(cur, e + 2, why="st") is None, "меньшая эпоха принята"
    assert main.meta() == m


def test_adopt_moves_own_unconfirmed_events_out_like_pass(main):
    holding(main)
    _decide(main, "a")
    e = main.meta().epoch
    with main.tx() as cur:
        main.store.adopt(cur, e + 1, why="st", fork=0)
    assert main.events() == (), "свои неподтверждённые остались к отправке после уступки"


# ── hand_over ────────────────────────────────────────────────────────────────

def test_handing_over_with_everything_confirmed_passes_the_epoch_at_the_confirmed_point(main):
    holding(main)
    _decide(main, "a", "b")
    last = main.store.last_i()
    main.store.acked_put(last)
    e = main.meta().epoch
    with main.tx() as cur:
        m = main.store.hand_over(cur, why="button")
    assert m is not None
    assert (m.epoch, m.holder, m.role, m.fork, m.applied) == (e + 1, "peer", "following", last, last), m


def test_handing_over_with_an_unconfirmed_event_is_none_and_changes_nothing(main):
    """Передача бота кнопкой не оставляет хвоста: пока не всё подтверждено — не передаём."""
    holding(main)
    _decide(main, "a", "b")
    main.store.acked_put(main.store.last_i() - 1)
    m = main.meta()
    with main.tx() as cur:
        assert main.store.hand_over(cur, why="button") is None
    assert main.meta() == m


# ── lift ─────────────────────────────────────────────────────────────────────

def test_lifting_raises_my_epoch_and_keeps_me_holder_with_own_events_under_it(main):
    """База восстановлена из копии: эпоха моей линии у второй стороны больше — мои события едут под новой."""
    holding(main)
    _decide(main, "a", "b")
    e = main.meta().epoch
    with main.tx() as cur:
        m = main.store.lift(cur, e + 4, why="jstale")
    assert m is not None and (m.epoch, m.holder, m.role) == (e + 4, "self", "holder"), m
    assert {ev.e for ev in main.events()} == {e + 4}, "неподтверждённые остались под прежней эпохой"


def test_lifting_to_a_smaller_or_equal_epoch_or_while_following_is_none(main):
    holding(main)
    e = main.meta().epoch
    with main.tx() as cur:
        assert main.store.lift(cur, e, why="same") is None
    following(main)
    m = main.meta()
    with main.tx() as cur:
        assert main.store.lift(cur, m.epoch + 9, why="follower") is None, "следующий поднял эпоху как держатель"
    assert main.meta() == m


# ── follow_epoch, repoint ────────────────────────────────────────────────────

def test_following_takes_the_holders_epoch_number_and_keeps_the_role(main):
    following(main)
    e = main.meta().epoch
    with main.tx() as cur:
        assert main.store.follow_epoch(cur, e + 2) is None
    m = main.meta()
    assert (m.epoch, m.holder, m.role) == (e + 2, "peer", "following"), m


def test_repoint_moves_the_point_and_the_applied_and_keeps_epoch_and_role(main):
    following(main, fork=0)
    before = main.meta()
    with main.tx() as cur:
        assert main.store.repoint(cur, 7, why="fresh_st") is True
    m = main.meta()
    assert (m.fork, m.applied, m.epoch, m.holder, m.role) == (7, 7, before.epoch, "peer", "following"), m


# ── fence / unfence ──────────────────────────────────────────────────────────

def test_a_fence_reason_makes_the_holder_fenced_in_the_same_epoch(main):
    holding(main)
    e = main.meta().epoch
    with main.tx() as cur:
        m = main.store.fence(cur, "quorum")
    assert m is not None and (m.role, m.fence, m.epoch, m.holder) == ("fenced", ("quorum",), e, "self"), m


def test_the_same_fence_reason_twice_is_none(main):
    holding(main)
    with main.tx() as cur:
        main.store.fence(cur, "quorum")
    m = main.meta()
    with main.tx() as cur:
        assert main.store.fence(cur, "quorum") is None
    assert main.meta() == m


def test_a_fence_while_the_peer_holds_is_none(main):
    following(main)
    m = main.meta()
    with main.tx() as cur:
        assert main.store.fence(cur, "start") is None
    assert main.meta() == m


def test_fenced_stays_until_the_last_reason_is_lifted(main):
    """Кворум ещё против, а стартовая причина снята — запись не открывается."""
    holding(main)
    e = main.meta().epoch
    with main.tx() as cur:
        main.store.fence(cur, "quorum")
        main.store.fence(cur, "start")
    with main.tx() as cur:
        m = main.store.unfence(cur, "start")
    assert m is not None and (m.role, m.fence) == ("fenced", ("quorum",)), m
    with main.tx() as cur:
        m = main.store.unfence(cur, "quorum")
    assert m is not None and (m.role, m.fence, m.epoch) == ("holder", (), e), m


def test_unfencing_a_reason_that_is_not_there_is_none(main):
    holding(main)
    with main.tx() as cur:
        main.store.fence(cur, "quorum")
    m = main.meta()
    with main.tx() as cur:
        assert main.store.unfence(cur, "members") is None
    assert main.meta() == m


def test_a_fenced_holder_refuses_decisions_and_writes_again_after_unfence(main):
    """Ограждение — без права записи: решение под ним — отказ кодом ядра, после снятия — снова пишется."""
    holding(main)
    with main.tx() as cur:
        main.store.fence(cur, "hook")
    with pytest.raises(WriteHeld):
        main.write("INSERT INTO toy_dec (name) VALUES ('fenced')")
    assert main.rows("toy_dec") == [], "решение под ограждением легло в базу"
    with main.tx() as cur:
        main.store.unfence(cur, "hook")
    main.write("INSERT INTO toy_dec (name) VALUES ('open')")
    assert [r[1] for r in main.rows("toy_dec")] == ["open"]


# ── rearm ────────────────────────────────────────────────────────────────────

def test_rearm_while_holding_here_is_a_tail_clash_and_changes_nothing(guest):
    holding(guest)
    m = guest.meta()
    with pytest.raises(TailClash) as e:
        with guest.tx() as cur:
            guest.store.rearm(cur, why="button")
    assert e.value.why == "holder_here"
    assert guest.meta() == m


def test_rearm_makes_the_yielded_guest_holder_of_the_next_epoch_at_the_applied_point(guest):
    holding(guest)
    _decide(guest, "a")
    guest.store.acked_put(guest.store.last_i())
    with guest.tx() as cur:
        guest.store.hand_over(cur, why="yield")
    before = guest.meta()
    with guest.tx() as cur:
        got = guest.store.rearm(cur, why="button")
    assert isinstance(got, Rearmed) and got.finalized == 0, got
    m = guest.meta()
    assert got.meta == m
    assert (m.epoch, m.holder, m.role, m.fork) == (before.epoch + 1, "self", "holder", before.applied), m


def test_rearm_lowers_the_number_counter_to_the_point(guest):
    """Единственное место, где номер переиспользуется: основа применяет события новой эпохи строго с точки + 1."""
    holding(guest)
    _decide(guest, "a")
    guest.store.acked_put(guest.store.last_i())
    with guest.tx() as cur:
        guest.store.hand_over(cur, why="yield")
    point = guest.meta().applied
    guest.store.bump(point + 20)
    with guest.tx() as cur:
        guest.store.rearm(cur, why="button")
    _decide(guest, "b")
    assert [ev.i for ev in guest.events(point)] == [point + 1], "номер после возврата записи — не с точки + 1"


def test_rearm_brings_the_held_tail_back_as_events_of_the_new_epoch_under_the_same_numbers(guest):
    holding(guest)
    _decide(guest, "a", "b", "c")
    nums = [ev.i for ev in guest.events()]
    with guest.tx() as cur:
        guest.store.pass_(cur, holder="peer", role="following", why="yield", fork=0)
    assert guest.events() == (), "условие: хвост отложен"
    with guest.tx() as cur:
        guest.store.rearm(cur, why="button")
    e = guest.meta().epoch
    got = guest.events()
    assert [ev.i for ev in got] == nums, "номера отложенного хвоста сменились"
    assert {ev.e for ev in got} == {e}, "отложенный хвост вернулся не под новой эпохой"


def test_rearm_with_events_after_the_point_is_a_tail_clash(guest):
    holding(guest)
    _decide(guest, "a")
    with guest.tx() as cur:
        guest.store.pass_(cur, holder="peer", role="following", why="back", fork=0, keep_own=True)
    m = guest.meta()
    with pytest.raises(TailClash) as e:
        with guest.tx() as cur:
            guest.store.rearm(cur, why="button")
    assert e.value.why == "events_after_fork"
    assert guest.meta() == m


# ── aside ────────────────────────────────────────────────────────────────────

def test_aside_writes_the_followers_own_pair_record_without_an_event(main):
    """Удаление пары у следующего: запись о самой паре не отвергается и второй стороне не уходит."""
    following(main)
    last = main.store.last_i()
    with main.store.aside() as cur:
        cur.execute("INSERT INTO toy_dec (name) VALUES ('pair')")
    assert [r[1] for r in main.rows("toy_dec")] == ["pair"]
    assert main.store.last_i() == last and main.events() == (), "запись под отметкой применения ушла событием"


def test_a_failure_inside_aside_rolls_back_the_write_and_the_mark(main):
    following(main)
    with pytest.raises(RuntimeError):
        with main.store.aside() as cur:
            cur.execute("INSERT INTO toy_dec (name) VALUES ('pair')")
            raise RuntimeError("отказ внутри")
    assert main.rows("toy_dec") == [], "запись пережила отказ"
    with pytest.raises(WriteHeld):
        main.write("INSERT INTO toy_dec (name) VALUES ('after')")


# ── одной фиксацией ──────────────────────────────────────────────────────────

def _fenced(j: Jst) -> None:
    holding(j)
    with j.tx() as cur:
        j.store.fence(cur, "quorum")


CHANGES = {
    "pass_": (holding, lambda s, c, m: s.pass_(c, holder="peer", role="following", why="x")),
    "adopt": (holding, lambda s, c, m: s.adopt(c, m.epoch + 2, why="x")),
    "hand_over": (holding, lambda s, c, m: s.hand_over(c, why="x")),
    "lift": (holding, lambda s, c, m: s.lift(c, m.epoch + 3, why="x")),
    "follow_epoch": (following, lambda s, c, m: s.follow_epoch(c, m.epoch + 2)),
    "repoint": (following, lambda s, c, m: s.repoint(c, m.fork + 4, why="x")),
    "fence": (holding, lambda s, c, m: s.fence(c, "members")),
    "unfence": (_fenced, lambda s, c, m: s.unfence(c, "quorum")),
}


@pytest.mark.parametrize("op", sorted(CHANGES))
def test_a_role_change_rolled_back_with_the_callers_transaction_leaves_the_old_row(main, op):
    """Роль и строка автомата — одной фиксацией: сорвался переход — строка эпохи прежняя."""
    prepare, change = CHANGES[op]
    prepare(main)
    before = main.meta()
    with pytest.raises(RuntimeError):
        with main.tx() as cur:
            got = change(main.store, cur, before)
            assert got is not False and (got is not None or op == "follow_epoch"), f"{op}: условие — переход состоялся"
            assert main.store.meta(cur) != before, f"{op}: условие — строка в транзакции сменилась"
            raise RuntimeError("переход сорвался")
    assert main.meta() == before, f"{op}: смена роли пережила откат"


def test_rearm_rolled_back_with_the_callers_transaction_leaves_the_old_row(guest):
    following(guest)
    before = guest.meta()
    with pytest.raises(RuntimeError):
        with guest.tx() as cur:
            guest.store.rearm(cur, why="button")
            raise RuntimeError("переход сорвался")
    assert guest.meta() == before


@pytest.mark.parametrize("rollback", [False, True])
def test_after_an_epoch_change_the_connection_is_back_to_normal_sync(main, rollback):
    """Переход эпохи — под FULL, а дальше опрос трафика пишет под NORMAL: иначе fsync на каждый коммит."""
    holding(main)
    try:
        with main.tx() as cur:
            main.store.pass_(cur, holder="peer", role="following", why="x")
            if rollback:
                raise RuntimeError("переход сорвался")
    except RuntimeError:
        pass
    assert sync_level(main.kernel) == 1, "соединение осталось под synchronous = FULL"
