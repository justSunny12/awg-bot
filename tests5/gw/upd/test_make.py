"""Самопроверка обвязки стенда `gw.upd`: шов ожидания пропускает короткие сроки сразу и держит простой до события,
подставная установка будит ожидание теста, ответы читаются словарём провода.

Цена ошибки: шов, который ждёт по настоящим часам, — тест паузы перед установкой идёт минуты; шов, который не
отпускает простой по остановке, — задача висит после теста; ответ стенда не по словарю — тесты сверяют подставку.
"""
from __future__ import annotations

import threading

from awgbot.agent.updates import model as updates_model
from awgbot.agent.updates.model import ReleaseRef
from awgbot.agent.wire.gwchan import reasons
from tests5.kit import FakeClock

from ._make import TARGET, UPD_ID, Scene, Waiter, upd_word


def test_a_short_wait_passes_at_once_and_moves_the_clock():
    clock = FakeClock()
    waiter = Waiter(clock, threading.Event())
    assert waiter(threading.Event(), updates_model.BUSY_POLL_S) is False
    assert clock.monotonic() == updates_model.BUSY_POLL_S and waiter.asked == [updates_model.BUSY_POLL_S]


def test_a_long_wait_stands_until_the_stop():
    clock = FakeClock()
    stop = threading.Event()
    waiter = Waiter(clock, stop)
    done = threading.Event()

    def idle():
        waiter(threading.Event(), 3600)
        done.set()
    t = threading.Thread(target=idle)
    t.start()
    assert not done.wait(0.05), "долгое ожидание прошло без события"
    stop.set()
    t.join(5)
    assert done.is_set() and clock.monotonic() == 0


def test_the_fake_install_wakes_the_test_and_the_ack_reads_by_the_dictionary():
    scene = Scene(FakeClock())
    seen = threading.Event()

    def watch():
        scene.wait_for(lambda: bool(scene.applies()), 5)
        seen.set()
    t = threading.Thread(target=watch)
    t.start()
    scene.updates.apply(ReleaseRef(tag=TARGET, asset_url=None, sha256=None, sig_url=None, generation=0), UPD_ID,
                        TARGET)
    t.join(5)
    assert seen.is_set()
    scene.channel.queue("upd_ack", {"id": UPD_ID, "state": "refused", "step": "", "version": "5.0.1",
                                    "why": reasons.pack_reason("upd", reasons.Reason("busy"))})
    assert scene.acks() == [(UPD_ID, "refused", "busy")]


def test_the_upd_word_passes_the_dictionary():
    body = upd_word()
    assert (body["id"], body["target"], body["hold"], body["why"]) == (UPD_ID, TARGET, True, "fleet")
