"""Замки своих голосующих: вход целиком под замком входов, чтения — мимо него, соседи — вне замка памяти."""
from __future__ import annotations

import threading

import pytest

from tests5.reserve.qsock._own import H, RESEND_S, STEP, make, up, want_h, want_r, watched


@pytest.fixture(autouse=True)
def _journal(caplog):
    yield from watched(caplog)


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
