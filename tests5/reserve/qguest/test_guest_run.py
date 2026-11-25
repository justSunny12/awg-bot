"""Долгая задача гостя: сроки машины лидера оборотами без такта, остановка, закрытие, повторный запуск.

Цена ошибки: лишение кворума ждёт очередного такта, и гость пишет дольше, чем линии обещано цифрами; задача не
выходит по остановке; сокет ответчика переживает задачу.
"""
from __future__ import annotations

import threading

from awgbot.agent.reserve.quorum.dgram import HostDgram
from awgbot.agent.wire.quorum.addrs import responder_addr
from tests5.reserve.qsock._make import PORT, Stop

from ._make import T, build

TERM = T.yes_window_s + T.down_s
CLONE_A = responder_addr("a", clone=True)


def _flow(rig) -> None:
    """Время идёт, пока шов ждёт пробу."""
    rig.net.on_recv = lambda t: rig.shift(t) if t > 0 else None


def _spin_until(rig, start: float, term: float) -> None:
    for _ in range(int(4 * term) + 8):
        if rig.clock.monotonic() - start >= term:
            return
        rig.turn()


def test_quorum_loss_fences_exactly_at_the_term_by_turns_alone(tmp_path):
    """Цена ошибки: лишение ждёт очередного такта, и гость пишет дольше, чем линии обещано цифрами."""
    rig = build(tmp_path, epoch=0).lead()
    _flow(rig)
    start = rig.clock.monotonic()
    _spin_until(rig, start, TERM - 1)
    assert rig.clock.monotonic() - start == TERM - 1 and rig.state() == "leading", "за секунду до срока"
    assert rig.data().fenced is None
    rig.turn()
    at = rig.clock.moment()
    assert rig.clock.monotonic() - start == TERM
    fenced = rig.data().fenced
    assert rig.state() == "fenced" and fenced is not None and fenced.since == at
    assert rig.opener.calls == [(CLONE_A, PORT)], "сокет ответчика открыт по составу настоящей стороны"


def test_the_unarmed_guest_is_not_fenced_by_the_same_turns(tmp_path):
    """Цена ошибки: оборот отнимает запись у гостя, державшего эпоху по решению о переезде."""
    rig = build(tmp_path).word()
    rig.see("a")
    _flow(rig)
    start = rig.clock.monotonic()
    _spin_until(rig, start, TERM + 5)
    assert rig.clock.monotonic() - start >= TERM + 5, "время стенда не шло"
    assert rig.data().fenced is None and rig.roles == [] and rig.state() == "off"


def test_run_returns_after_the_stop_and_closes_the_socket(tmp_path):
    """Цена ошибки: сокет ответчика остаётся открытым после остановки задачи."""
    rig = build(tmp_path).word()
    rig.quo.run(Stop(turns=3))
    assert rig.net.count("dgram.recv") == 3 and rig.net.count("dgram.close") == 1
    assert len(rig.opener.calls) == 1


def test_second_run_opens_the_socket_again_at_once(tmp_path):
    """Цена ошибки: перезапущенная задача секунды стоит без ответчика."""
    rig = build(tmp_path).word()
    rig.quo.run(Stop(turns=3))
    assert len(rig.opener.calls) == 1
    rig.quo.run(Stop(turns=1))
    assert rig.opener.calls == [(CLONE_A, PORT)] * 2 and rig.net.count("dgram.close") == 2


def test_real_thread_leaves_within_the_stop_term(tmp_path):
    """Цена ошибки: остановка процесса ждёт задачу до предела и рвёт её посреди оборота."""
    rig = build(tmp_path, dgram=HostDgram()).word()
    rig.opener.fail = OSError("DUMMY")
    stop = threading.Event()
    thread = threading.Thread(target=rig.quo.run, args=(stop,), daemon=True)
    thread.start()
    assert rig.opener.called.wait(5), "первый оборот не дошёл до сокета"
    stop.set()
    thread.join(3)
    assert not thread.is_alive()
