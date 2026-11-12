"""Модуль канала Telegram на подставном исполнителе: забрать, передать, проверить,
подготовить.

Цена ошибки: слово «отвечаю я» до снятого вебхука — основа считает канал своим, а он у
второй стороны; опрос, пущенный до слова, — его перепроверка затирает слово старым;
счёт, не начатый заново новой эпохой, — второй эпизод недоступного Telegram проходит
молча; «сказать человеку» дважды — шум; передача, сказавшая «передано» без
подтверждённой пачки, — сообщения у второй стороны второй раз.
"""
from __future__ import annotations

import pytest

from awgbot.agent.channels.telegram.model import HookInfo, PeerRef
from awgbot.agent.channels.telegram.ops import Telegram

pytestmark = pytest.mark.unit


class _Exec:
    def __init__(self, log):
        self.log, self.delete_ok, self.stop_ok, self.info = log, False, True, None

    def webhook_info(self):
        self.log.append("info")
        return self.info

    def delete_webhook(self):
        self.log.append("delete")
        return self.delete_ok

    def poll_start(self):
        self.log.append("start")
        return True

    def poll_stop(self):
        self.log.append("stop")
        return self.stop_ok

    def set_webhook(self, port, cert):
        raise AssertionError("в этом выпуске не зовётся")

    def release(self):
        raise AssertionError("в этом выпуске не зовётся")


class _Ports:
    def __init__(self, log):
        self.log, self.fail = log, None

    def mine(self):
        self.log.append("mine")
        if self.fail:
            raise self.fail

    def allow(self):
        self.log.append("allow")
        if self.fail:
            raise self.fail


@pytest.fixture()
def tg():
    log: list = []
    ex, ports = _Exec(log), _Ports(log)
    return Telegram(executor=ex, ports=ports), ex, ports, log


def test_a_take_telegram_does_not_answer_is_retry_with_the_count(tg):
    chan, ex, _ports, log = tg
    assert [chan.take(5, False, step="take_tg").tries for _ in range(3)] == [1, 2, 3]
    taken = chan.take(5, False, step="take_tg")
    assert taken.state == "retry" and not taken.stuck and log == ["delete"] * 4, log


def test_the_count_is_kept_per_epoch_and_kind_of_step(tg):
    chan, *_ = tg
    for _ in range(3):
        chan.take(5, False, step="take_tg")
    assert chan.take(5, True, step="take_home").tries == 1, "другой вид шага — свой счёт"
    assert chan.take(5, False, step="take_tg").tries == 4
    assert chan.take(6, False, step="take_tg").tries == 1, "новая эпоха — счёт заново"
    assert chan.tries(5, "take_tg") == 0, "попытки прежней эпохи — уже не подряд"


def test_a_successful_take_writes_mine_after_the_webhook_and_before_the_polling(tg):
    chan, ex, _ports, log = tg
    chan.take(5, False, step="take_tg")
    ex.delete_ok = True
    taken = chan.take(5, False, step="take_tg")
    assert taken.state == "taken" and taken.tries == 2
    assert log == ["delete", "delete", "mine", "start"], log
    assert chan.tries(5, "take_tg") == 0, "удача снимает счёт"


def test_the_word_that_could_not_be_written_does_not_start_the_polling(tg):
    chan, ex, ports, log = tg
    ex.delete_ok, ports.fail = True, OSError("база занята")
    with pytest.raises(OSError):
        chan.take(5, False, step="take_tg")
    assert log == ["delete", "mine"], log


@pytest.mark.parametrize("ok", [False, True])
def test_stuck_is_said_once_on_the_named_attempt_whatever_its_outcome(tg, ok):
    chan, ex, *_ = tg
    got = []
    for n in range(1, 6):
        ex.delete_ok = ok and n == 3
        got.append(chan.take(5, False, step="take_tg", tell_at=3).stuck)
        if ex.delete_ok:
            break
    assert got[:3] == [False, False, True] and not any(got[3:]), got


def test_no_threshold_no_stuck(tg):
    chan, *_ = tg
    assert not any(chan.take(5, True, step="pult_take").stuck for _ in range(200))


def test_without_an_executor_take_is_retry_hand_failed_check_unknown():
    log: list = []
    chan = Telegram(ports=_Ports(log))
    assert chan.take(1, True, step="x").state == "retry"
    assert chan.hand(1).state == "failed"
    assert chan.check().owner == "unknown" and log == []


@pytest.mark.parametrize("ok, state", [(True, "handed"), (False, "failed")])
def test_hand_is_the_stop_with_the_batch_confirmed(tg, ok, state):
    chan, ex, _ports, log = tg
    ex.stop_ok = ok
    assert chan.hand(3).state == state and log == ["stop"]


@pytest.mark.parametrize("info, owner", [
    (None, "unknown"), (HookInfo(url="", pending=0), "mine"), (HookInfo(url="https://203.0.113.9/DUMMY", pending=2), "peer"),
])
def test_check_asks_the_executor(tg, info, owner):
    chan, ex, _ports, log = tg
    ex.info = info
    assert chan.check().owner == owner and log == ["info"]


def test_prepare_tells_the_guest_and_a_refusal_goes_up_as_before(tg):
    chan, _ex, ports, log = tg
    assert chan.prepare(PeerRef(name="Alpha")).state == "ready" and log == ["allow"]
    ports.fail = OSError("закладка не легла")
    with pytest.raises(OSError):
        chan.prepare(PeerRef(name="Alpha"))
