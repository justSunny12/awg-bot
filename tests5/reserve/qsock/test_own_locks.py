"""Замки своих голосующих: вход целиком под замком входов, чтения — мимо него, соседи — вне замка памяти."""
from __future__ import annotations

import threading

import pytest

from awgbot.agent.wire.quorum import addrs, probe as probe_wire
from tests5.reserve.qsock._make import SRC_PORT, reply_to
from tests5.reserve.qsock._own import (H, R, REPLY_S, RESEND_N, RESEND_S, STEP, Stop, make, up, want_h, want_r,
                                       watched)


@pytest.fixture(autouse=True)
def _journal(caplog):
    yield from watched(caplog)


def held_on_host(rig):
    """Служба хоста стоит на открытии сокета зонда, пока тест не отпустит: событие «такт дошёл» и событие
    «отпустить»."""
    inside, release = threading.Event(), threading.Event()
    note = rig._note

    def spy(what, *also, **args):
        if what == "host.socket" and args["purpose"] == "quo_probe":
            inside.set()
            release.wait(30)
        return note(what, *also, **args)

    rig._note = spy                                      # каждый вызов соседа стенд проводит через это место
    return inside, release


def test_turn_does_not_wait_for_the_tick_in_progress():
    """Цена ошибки: служба хоста висит под тактом — оборот долгой задачи стоит вместе с ним."""
    rig = up(want_h())
    rig.seeing(H)
    rig.shift(STEP + REPLY_S + RESEND_N * RESEND_S)      # обороту есть что слать
    rig.wants(want_h(), want_r())
    inside, release = held_on_host(rig)
    tick = threading.Thread(target=rig.tick, daemon=True)
    tick.start()
    assert inside.wait(30), "такт не дошёл до службы хоста"
    before = len(rig.net(H).tried)
    rig.mark()
    done = threading.Event()
    turn = threading.Thread(target=lambda: (rig.turn(), done.set()), daemon=True)
    turn.start()
    try:
        assert done.wait(10), "оборот ждёт идущий такт"
        assert rig.names("net.send", "net.recv", "session.say") == []
        assert rig.voters.wait_s() is not None           # срок оборота читается и при занятом входе
    finally:
        release.set()
        tick.join(30)
    assert not tick.is_alive()
    # пропущенную половину оборота исполнил сам такт
    assert len(rig.net(H).tried) == before + 1 and rig.probes(R)[0].w == "new"
    sent = len(rig.net(H).tried)
    rig.shift(STEP + REPLY_S + RESEND_N * RESEND_S)
    rig.turn()
    assert len(rig.net(H).tried) == sent + 1, "после выхода такта оборот не исполнил срок"


def test_task_turn_answers_probes_while_tick_stands_on_host():
    """Цена ошибки: пока служба хоста висит, ответчик молчит — голосующие второй стороны теряют лидера из виду."""
    rig = make(want_h(), build=True)
    rig.on_probe = reply_to
    task, resp = rig.socks.task, rig.nets[0]
    resp.src = (addrs.node_addr("a", "b"), SRC_PORT)
    task.turn(Stop())                                    # первый оборот открывает сокет ответчика
    assert resp.fd is not None
    inside, release = held_on_host(rig)
    tick = threading.Thread(target=rig.tick, daemon=True)
    tick.start()
    assert inside.wait(30), "такт не дошёл до службы хоста"
    asked = probe_wire.Probe("a", 1, "b", 0, "see", 7)
    resp.queue.append(asked.encode())
    done = threading.Event()
    turn = threading.Thread(target=lambda: (task.turn(Stop()), done.set()), daemon=True)
    turn.start()
    try:
        assert done.wait(10), "оборот долгой задачи ждёт идущий такт"
        answers = [(probe_wire.Reply.parse(data), to) for data, to, _ in resp.tried]
        assert [(r.s, to) for r, to in answers] == [(7, resp.src)]
        assert rig.nets[-1].tried == [], "проба своего зонда ушла мимо идущего такта"
    finally:
        release.set()
        tick.join(30)
    assert not tick.is_alive()
    assert [p.w for p in rig.probes(H)] == ["new"]       # срок первой пробы исполнил сам такт
    rig.reply(H)
    for _ in range(80):
        if len(rig.net(H).tried) >= 2:
            break
        task.turn(Stop())
    assert len(rig.net(H).tried) >= 2, "после выхода такта обороты не исполняют сроки голосующих"


def standing(rig):
    """Оборот из второго потока стоит на слове второй стороне: замок входов занят, взгляд уже `see`. Ответ — как
    его отпустить."""
    rig.reply(H)
    rig.turn()
    rig.shift(RESEND_S)
    rig.turn()
    rig.reply(H)
    inside, release = threading.Event(), threading.Event()
    rig.on_say = lambda: (inside.set(), release.wait(30))
    first = threading.Thread(target=rig.turn, daemon=True)
    first.start()
    assert inside.wait(30), "первый вход не дошёл до слова"
    rig.on_say = None

    def free():
        release.set()
        first.join(30)

    return free


ENTRIES = {
    "close": lambda v: v.close(),
    "epoch_in": lambda v: v.epoch_in(H, 5),
    "raise_to": lambda v: v.raise_to(H, 5),
    "rollback": lambda v: v.rollback(H),
    "restart": lambda v: v.restart(H),
    "pause": lambda v: v.pause("b", 30),
}


@pytest.mark.parametrize("entry", sorted(ENTRIES))
def test_entry_waits_for_the_entry_in_progress(entry):
    """Цена ошибки: вход стороны кандидата меняет эпоху или сокет посреди чужого оборота — проба и слово о взгляде
    расходятся с машиной."""
    rig = up(want_h())
    free = standing(rig)
    done = threading.Event()
    second = threading.Thread(target=lambda: (ENTRIES[entry](rig.voters), done.set()), daemon=True)
    second.start()
    try:
        # отсутствие исхода иначе не наблюдается: пока первый вход стоит, второй не кончается
        assert not done.wait(0.2)
    finally:
        free()
    assert done.wait(30), "второй вход не дождался первого"
    second.join(30)


def test_reads_do_not_wait_for_the_entry_in_progress():
    """Чтения зовут из чужих потоков и транзакций: вход, стоящий на соседе, их не держит."""
    rig = up(want_h())
    free = standing(rig)
    v, got = rig.voters, []
    reader = threading.Thread(
        target=lambda: got.append((v.view(H), v.seen(H).view, v.names(), v.wait_s(), v.hold_by(None))), daemon=True)
    reader.start()
    reader.join(10)
    try:
        assert got, "чтение ждёт замка входов"
        assert got[0][:3] == ("see", "see", (H,)) and got[0][3] is not None
    finally:
        free()


def test_neighbours_are_called_outside_memory_lock():
    """Цена ошибки: служба хоста или сессия под замком памяти — чтения карточки и кандидата стоят вместе с ней."""
    rig = make(want_h(), want_r())
    held = []
    note = rig._note

    def spy(what, *also, **args):
        held.append((what, rig.voters.lock.locked()))
        return note(what, *also, **args)

    rig._note = spy                                      # каждый вызов соседа стенд проводит через это место
    rig.voters.hold_by(rig.hold)
    rig.tick()
    rig.settle(H)
    rig.shift(STEP)
    rig.turn()
    rig.wants(want_r())
    rig.tick()
    rig.voters.close()
    called = {what for what, _ in held}
    assert {"lead.st_part", "lead.proposed", "lead.probe_sent", "session.peer_st", "session.said", "host.socket",
            "net.adopt", "net.send", "net.recv", "net.close", "hold"} <= called
    # разброс — чистая функция, не сосед: его зовёт шаг машины под замком памяти
    assert [what for what, locked in held if locked and what != "spread"] == []
