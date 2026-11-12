"""Счёт попыток взять канал Telegram, когда эпоха не прочиталась (0: база занята,
отказ чтения), и пороги вебхука у рычага и пульта.

- попытка с эпохой 0 — не другая эпоха: счёт настоящей эпохи шага не стирается и
  идёт дальше; настоящая эпоха после такой попытки берёт её счёт себе; попытка
  настоящей другой эпохи начинает счёт заново, как прежде;
- порог «сказать человеку» после попыток с непрочитанной эпохой приходит на своём
  номере попытки;
- у рычага возврата и пульта своих имён порогов вебхука нет: подмена порога модуля
  канала видна обоим вердиктам.

Цена ошибки: один занятый такт посреди недоступного Telegram — и уведомление
«бот не отвечает» приходит на сотню попыток позже; подмена прежнего имени порога в
тесте или на стенде — рукоятка, которая ничего не меняет.
"""
from __future__ import annotations

import pytest

from awgbot.agent.channels.telegram import right
from awgbot.agent.channels.telegram.ops import Telegram

pytestmark = pytest.mark.unit


class _Exec:
    def __init__(self):
        self.delete_ok = False

    def delete_webhook(self):
        return self.delete_ok

    def poll_start(self):
        return True


class _Ports:
    def mine(self):
        pass

    def allow(self):
        pass


def _chan():
    ex = _Exec()
    return Telegram(executor=ex, ports=_Ports()), ex


def test_an_unread_epoch_does_not_wipe_the_count_of_the_real_one():
    chan, _ex = _chan()
    assert [chan.take(7, False, step="take_tg").tries for _ in range(3)] == [1, 2, 3]
    assert chan.take(0, False, step="take_tg").tries == 4, "непрочитанная эпоха стёрла счёт"
    assert chan.take(7, False, step="take_tg").tries == 5
    assert chan.tries(7, "take_tg") == 5


def test_a_real_epoch_after_unread_ones_takes_their_count():
    chan, _ex = _chan()
    assert [chan.take(0, False, step="take_tg").tries for _ in range(2)] == [1, 2]
    assert chan.take(7, False, step="take_tg").tries == 3
    assert chan.tries(7, "take_tg") == 3 and chan.tries(0, "take_tg") == 0


def test_another_real_epoch_still_starts_over():
    chan, _ex = _chan()
    chan.take(7, False, step="take_tg")
    chan.take(0, False, step="take_tg")
    assert chan.take(8, False, step="take_tg").tries == 1
    assert chan.tries(7, "take_tg") == 0


def test_the_tell_comes_on_its_try_across_unread_epochs():
    chan, ex = _chan()
    stuck = [chan.take(e, False, step="take_home", tell_at=4).stuck for e in (5, 0, 5, 0)]
    assert stuck == [False, False, False, True]
    ex.delete_ok = True
    got = chan.take(0, False, step="take_home", tell_at=4)
    assert got.state == "taken" and got.tries == 5
    assert chan.tries(5, "take_home") == 0, "удача не сняла счёт"


def test_the_steps_keep_their_own_counts():
    chan, _ex = _chan()
    chan.take(7, False, step="take_tg")
    chan.take(0, False, step="pult_take")
    assert chan.tries(7, "take_tg") == 1 and chan.tries(0, "pult_take") == 1


# ── пороги вебхука: одни у модуля канала ─────────────────────────────────────

def test_the_lever_and_the_pult_read_the_thresholds_of_the_channel_module(monkeypatch):
    from awgbot.agent.channels.telegram.pult import primary
    from awgbot.domain.services.reserve import outbound_return
    now = 1_000_000.0
    fresh = {"url": "https://203.0.113.9:8443/DUMMY", "pending_update_count": 2, "last_error_date": now - 120}
    assert outbound_return.webhook_answers(fresh, now) is False and primary.hook_failing(fresh, now) is True
    monkeypatch.setattr(right, "HOOK_ERR_S", 60)          # ошибка двухминутной давности — уже не свежая
    assert outbound_return.webhook_answers(fresh, now) is True and primary.hook_failing(fresh, now) is False
    for module in (primary, outbound_return):
        assert not hasattr(module, "FORCE_HOOK_ERR_S") and not hasattr(module, "FORCE_HOOK_PENDING_MAX")


def test_the_queue_threshold_patched_on_the_channel_module_reaches_the_lever(monkeypatch):
    from awgbot.domain.services.reserve import outbound_return
    info = {"url": "https://203.0.113.9:8443/DUMMY", "pending_update_count": right.HOOK_PENDING_MAX + 1}
    assert outbound_return.webhook_answers(info, 1_000_000.0) is False
    monkeypatch.setattr(right, "HOOK_PENDING_MAX", right.HOOK_PENDING_MAX + 1)
    assert outbound_return.webhook_answers(info, 1_000_000.0) is True
