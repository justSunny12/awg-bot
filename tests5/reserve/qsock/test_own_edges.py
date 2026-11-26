"""Края своих голосующих: эпизоды строк журнала, чтение сокета зонда, освежение записи, сбой посреди такта и оборота."""
from __future__ import annotations

import dataclasses

import pytest

from awgbot.agent.quorum.model import Timing
from awgbot.agent.reserve.quorum.model import PROBE_SOCK_RETRY_S
from awgbot.agent.reserve.quorum.probe_model import probe_iface
from awgbot.agent.reserve.quorum.sock_model import REPLY_POLL_S
from tests5.reserve.qsock._own import (H, R, REPLY_S, RESEND_N, RESEND_S, SPREAD, STEP, host_refused, lines, make,
                                       quo, up, want_h, want_r, watched)


@pytest.fixture(autouse=True)
def _journal(caplog):
    yield from watched(caplog)


def revive(rig, name=H):
    """До взгляда `see` ответом на каждую пробу; проба с `see` ушла и ждёт ответа."""
    for _ in range(60):
        if rig.voters.view(name) == "see":
            return
        rig.shift(1)
        rig.turn()
        rig.reply(name)
        rig.turn()
    raise AssertionError("взгляд не вернулся за отведённые обороты")


def lose(rig, name=H):
    """От `see` до `uns`: ответов нет все досылки."""
    for _ in range(REPLY_S + RESEND_N * RESEND_S):
        rig.shift(1)
        rig.turn()
    assert rig.voters.view(name) == "uns"


class TripOnSecond(list):
    """Перечень вызовов разброса стенда, который бросает на втором: сбой шага второй записи оборота."""

    def append(self, item):
        super().append(item)
        if len(self) == 2:
            raise RuntimeError("DUMMY")


# ── сокет зонда: чтение и закрытие ───────────────────────────────────────────
def test_empty_socket_is_read_once_per_turn():
    rig = up(want_h())
    rig.mark()
    rig.turn()
    assert rig.count("net.recv") == 1


def test_failed_read_ends_reading_for_the_turn_and_is_named_per_episode(caplog):
    rig = up(want_h())
    rig.breaks("net.recv", OSError("DUMMY"))
    rig.mark()
    rig.turn()
    assert rig.count("net.recv") == 1
    rig.turn()
    assert len(lines(caplog, "voter_recv")) == 1
    rig.mends("net.recv")
    rig.turn()
    rig.breaks("net.recv", OSError("DUMMY"))
    rig.turn()
    assert len(lines(caplog, "voter_recv")) == 2


def test_reply_read_before_failed_read_is_not_lost():
    """Цена ошибки: ответ уже снят с сокета, а машина его не получила — пропуск при живом лидере."""
    rig = up(want_h())
    reads = []

    def trip(timeout):
        reads.append(timeout)
        if len(reads) == 2:
            rig.breaks("net.recv", OSError("DUMMY"), times=1)

    rig.net(H).on_recv = trip
    rig.reply(H)
    rig.net(H).queue.append(b"junk")
    rig.turn()
    assert len(reads) == 2 and rig.voters.seen(H).last is not None


def test_datagrams_reach_machine_in_arrival_order():
    rig = up(want_h())
    rig.reply(H, e=3)
    rig.reply(H, e=5)                                    # тот же номер: после первого ответа проба уже не ждёт
    rig.turn()
    assert rig.voters.seen(H).epoch == 3


def test_failed_close_of_one_socket_leaves_the_rest():
    rig = up(want_h(), want_r())
    rig.breaks("net.close", OSError("DUMMY"))
    rig.voters.close()
    assert [n.closes for n in rig.nets] == [1, 1]
    rig.wants()
    rig.tick()
    assert rig.voters.names() == ()


def test_send_failure_line_once_until_a_probe_leaves(caplog):
    rig = up(want_h())
    rig.settle(H)
    rig.breaks("net.send", OSError("DUMMY"))
    rig.shift(STEP)
    rig.turn()
    rig.mends("net.send")
    rig.net(H).send_out = False                          # не ушла и без исключения: эпизод длится
    rig.shift(STEP)
    rig.turn()
    rig.breaks("net.send", OSError("DUMMY"))
    rig.shift(STEP)
    rig.turn()
    assert len(lines(caplog, "voter_send")) == 1
    rig.mends("net.send")
    rig.net(H).send_out = True
    rig.shift(STEP)
    rig.turn()
    assert rig.flags()[-1] is True
    rig.reply(H)
    rig.turn()
    rig.breaks("net.send", OSError("DUMMY"))
    rig.shift(STEP)
    rig.turn()
    assert len(lines(caplog, "voter_send")) == 2


# ── такт: кто меряет слепоту, что освежается ─────────────────────────────────
@pytest.mark.parametrize("l, target", [("b", "r"), ("a", "h")])
def test_only_voter_to_responder_of_other_side_measures_blindness(l, target):
    """Мера слепоты — цель `h` и линия не своя разом: ни чужая линия с целью `r`, ни своя с целью `h`."""
    base = want_h() if target == "h" else want_r()
    w = dataclasses.replace(base, l=l, name=probe_iface(l, target))
    rig = up(w)
    assert len(rig.net(str(w.name)).tried) == 1
    assert rig.flags() == [False]


def test_unexpected_failure_of_plan_stays_inside_the_tick(caplog):
    rig = up(want_h())
    rig.settle(H)
    rig.shift(STEP)
    rig.mark()
    rig.voters.probe_tick({H: None})
    assert len(lines(caplog, "voter_tick")) == 1
    assert rig.count("net.send") == 1 and rig.voters.view(H) == "see"


def test_no_pair_and_nothing_wanted_says_nothing(caplog):
    rig = make()
    rig.st = None
    rig.tick()
    assert rig.flags() == [] and lines(caplog, "voter_tick") == []


def test_machine_takes_digits_of_own_side_at_birth():
    rig = make(want_h())
    rig.st = dataclasses.replace(rig.st, tm=Timing(probe_s=20).digits())
    rig.tick()
    rig.settle(H)
    assert rig.voters.wait_s() == pytest.approx(20 * SPREAD[0])
    rig.pair()                                           # цифры сменились — машина прежняя
    rig.tick()
    assert rig.voters.wait_s() == pytest.approx(20 * SPREAD[0])


def test_changed_addr_of_unopened_socket_waits_for_the_term():
    rig = make(want_h())
    rig.breaks("host.socket", host_refused())
    rig.tick()
    rig.wants(want_h(addr="192.0.2.77"))
    rig.mark()
    rig.shift(PROBE_SOCK_RETRY_S - 1)
    rig.tick()
    assert rig.count("host.socket") == 0
    rig.shift(1)
    rig.tick()
    assert [a["addr"] for a in rig.args("host.socket")] == ["192.0.2.77"] * 2


def test_responder_address_and_port_follow_wanted_and_own_side():
    rig = up(want_h(port=None))
    rig.settle(H)
    w = want_h(port=None)
    rig.wants(dataclasses.replace(w, probe=dataclasses.replace(w.probe, allowed="198.51.100.9")))
    rig.st = quo("a", port=8795)
    rig.tick()
    rig.shift(STEP)
    rig.turn()
    assert rig.net(H).tried[-1][1] == ("198.51.100.9", 8795)


def test_absent_peer_state_is_generation_not_named_without_a_line(caplog):
    """Её `st` пропал — поколение не названо, а не «прежнее»: «не узнать» здесь только исключение источника."""
    rig = up(want_h())
    rig.settle(H)
    rig.peer = None
    rig.tick()
    rig.shift(STEP)
    rig.turn()
    assert rig.probes(H)[-1].g == 1 and lines(caplog, "voter_gen") == []


def test_generation_failure_line_is_per_source(caplog):
    rig = up(want_h(), want_r())
    rig.breaks("session.peer_st")
    for _ in range(3):
        rig.tick()
    assert len(lines(caplog, "voter_gen")) == 1


def test_names_are_alphabetical_whatever_the_order_of_birth():
    rig = up(want_h())
    rig.wants(want_h(), want_r())
    rig.tick()
    assert rig.voters.names() == (R, H)


# ── оборот: что уходит и в каком порядке ─────────────────────────────────────
def test_probe_counted_by_machine_leaves_despite_failure_of_next_voter(caplog):
    """Цена ошибки: машина сочла пробу отправленной, а она не ушла — её молчание станет пропуском ответа."""
    rig = make(want_h(), want_r())
    rig.spreads = TripOnSecond()
    rig.tick()
    assert len(rig.net(R).tried) == 1 and rig.net(H).tried == []
    assert len(lines(caplog, "voter_tick")) == 1
    rig.tick()
    assert len(rig.net(R).tried) == 1 and len(rig.net(H).tried) == 1


def test_probes_leave_in_order_of_interfaces_and_before_words():
    rig = up(want_h(), want_r())
    assert [a["net"].name for a in rig.args("net.send")] == [R, H]
    rig.reply(H)
    rig.turn()
    rig.shift(RESEND_S)
    rig.turn()
    rig.reply(H)
    rig.mark()
    rig.turn()
    assert rig.names("net.send", "session.say") == ["net.send", "session.say"]


def test_word_carries_known_epoch():
    rig = up(want_h())
    rig.reply(H, e=7)
    rig.turn()
    rig.shift(RESEND_S)
    rig.turn()
    rig.reply(H, e=7)
    rig.turn()
    (w,) = rig.said()
    assert (w.w, w.e) == ("see", 7)


def test_probe_about_the_clone_carries_one_without_members_and_no_word():
    rig = make(want_r())
    rig.members = None
    rig.tick()
    rig.seeing(R)
    assert rig.said() == [] and {p.g for p in rig.probes(R)} == {1}


def test_word_failure_line_once_per_episode(caplog):
    rig = up(want_h())
    rig.breaks("session.said")
    revive(rig)
    lose(rig)
    assert len(rig.said()) == 2 and len(lines(caplog, "voter_say")) == 1
    rig.mends("session.said")
    revive(rig)
    rig.breaks("session.said")
    lose(rig)
    assert len(rig.said()) == 4 and len(lines(caplog, "voter_say")) == 2


def test_hold_failure_line_again_after_success(caplog):
    rig = up(want_h())
    rig.settle(H)
    rig.voters.hold_by(rig.hold)
    for broken in (True, False, True):
        (rig.breaks if broken else rig.mends)("hold")
        rig.shift(STEP)
        rig.turn()
        rig.reply(H)
        rig.turn()
    assert len(lines(caplog, "voter_hold")) == 2


# ── срок ожидания ────────────────────────────────────────────────────────────
def test_wait_after_missed_reply_is_until_resend():
    """Срок ответа вышел — частое ожидание кончилось: до досылки, а не шагом опроса."""
    rig = up(want_h())
    rig.seeing(H)
    rig.shift(REPLY_S)
    rig.turn()
    assert rig.voters.view(H) == "sus"
    assert rig.voters.wait_s() == pytest.approx(RESEND_S - REPLY_S)


def test_socket_reopened_on_new_address_does_not_wait_for_old_reply():
    rig = up(want_h())
    assert rig.voters.wait_s() == REPLY_POLL_S
    rig.wants(want_h(addr="192.0.2.77"))
    rig.tick()
    assert rig.net(H).fd is not None and rig.voters.wait_s() == pytest.approx(REPLY_S)


def test_socket_reopened_after_close_does_not_wait_for_old_reply():
    rig = up(want_h())
    rig.voters.close()
    assert rig.voters.wait_s() == pytest.approx(REPLY_S)
    rig.tick()
    assert rig.net(H).fd is not None and rig.voters.wait_s() == pytest.approx(REPLY_S)


def test_after_turn_nearest_deadline_is_strictly_later():
    """Обещание обороту долгой задачи: срок не остаётся на «сейчас» — иначе холостой круг."""
    rig = up(want_h(), want_r())
    for i in range(90):
        rig.shift(1)
        if i in (0, 5, 6, 30, 34):                       # ответы местами: и «вижу», и пропуски, и «не вижу»
            rig.reply(H)
        if i == 50:
            rig.voters.close()                           # дальше пробы не уходят: слепота
        rig.turn()
        assert rig.voters.wait_s() > 0, i
