"""Правило «диалог открыт» и положение интерфейса установки (порты `Dialog`, `Presence`).

Цена ошибки: строку участнику, который ещё не писал нынешнему боту, бот шлёт в никуда, Telegram
отказывает, и сообщение считается сказанным — человек его не увидит никогда; после первого
обращения к боту ждущие сообщения не приходят; сервер без настроенного Telegram считает
отсутствие бота сбоем и не копит уведомления; шлюз с неработающим ботом теряет события вместо того,
чтобы ждать бота, или шлёт срочное письмом мимо переключателя.
"""
from __future__ import annotations

import threading

import pytest

from awgbot.proto.eventq import To

from . import _make

MOVED = "evt_migration_device_moved"             # пользователю
ALARM = "evt_gateway_uplink_down"
CALM = "evt_interface_service_down"
DEVICE = {"id": 40, "name": "Ноутбук"}


def _to_user(st, pid: int) -> int:
    seq, = st.emit(MOVED, "", {"device": DEVICE}, to=[To("user", pid)])
    return seq


def _identity_commit(st) -> None:
    """Слово теста: `identity.seen` поставил отметку — коммит транзакции модуля `identity`."""
    with st.kernel.tx(owner="identity"):
        st.kernel.conn().execute("INSERT INTO action_log (at, actor, op, target, outcome, req) "
                                 "VALUES ('', 'telegram:1', 'identity.seen', '', 'ok', '')")


@pytest.fixture
def st(tmp_path):
    stand = _make.queue_stand(tmp_path)
    stand.people.add(_make.participant(1, _make.ADAPTER, roles=("admin",)), admin=True)
    yield stand
    stand.kernel.close()


# ── «диалог открыт» ──────────────────────────────────────────────────────────

@pytest.mark.parametrize("seen", [(None,), (_make.OTHER_ADAPTER,), ()],
                         ids=["never_wrote", "wrote_to_the_previous_bot", "no_telegram_binding"])
def test_a_row_to_a_participant_without_an_open_dialog_is_held(st, seen):
    st.people.add(_make.participant(5, *seen))
    seq = _to_user(st, 5)
    assert seq not in st.seqs(), "строка участнику без открытого диалога отдана боту"
    assert seq not in [e.seq for e in st.api.wait("telegram", timeout_s=0).events]


def test_one_binding_with_the_mark_of_the_current_bot_opens_the_dialog(st):
    st.people.add(_make.participant(5, None, _make.ADAPTER))
    seq = _to_user(st, 5)
    assert seq in st.seqs(), "отметка нынешнего бота у одной из привязок не открыла диалог"


def test_held_rows_do_not_go_into_the_digest(st):
    st.people.add(_make.participant(5, None))
    held = [_to_user(st, 5) for _ in range(12)]
    st.clock.shift(minutes=3)
    batch = st.api.wait("telegram", timeout_s=0)
    folded = {s for d in batch.digests for s in d.seqs}
    assert not folded & set(held), "придержанные строки вошли в сводку"


def test_the_mark_of_the_current_bot_releases_the_held_row(st):
    st.people.add(_make.participant(5, None))
    seq = _to_user(st, 5)
    assert seq not in st.seqs()
    st.people.add(_make.participant(5, _make.ADAPTER))       # identity.seen поставил отметку
    _identity_commit(st)
    assert seq in st.seqs(), "после отметки «диалог открыт» строка не отдана"


def test_a_commit_of_identity_wakes_the_waiting_subscriber(st):
    st.people.add(_make.participant(5, None))
    seq = _to_user(st, 5)
    got: list[object] = []
    waiter = threading.Thread(target=lambda: got.append(st.api.wait("telegram", timeout_s=20)))
    waiter.start()
    st.people.add(_make.participant(5, _make.ADAPTER))
    for _ in range(400):                                     # коммит мог прийти раньше начала ожидания
        if not waiter.is_alive():
            break
        _identity_commit(st)
        waiter.join(timeout=0.05)
    waiter.join(timeout=25)
    assert got and seq in [e.seq for e in got[0].events], "коммит identity не разбудил ожидание подписчика"


def test_a_held_row_still_ends_by_its_term(st):
    st.people.add(_make.participant(5, None))
    seq = _to_user(st, 5)
    st.clock.shift(days=2)
    st.people.add(_make.participant(5, _make.ADAPTER))
    assert seq not in st.seqs(), "придержанная строка пережила свой срок"


def test_a_row_to_a_role_is_given_when_any_holder_has_the_mark(st):
    st.people.add(_make.participant(1, None, roles=("admin",)), admin=True)
    held, = st.emit(CALM)
    assert held not in st.seqs(), "строка роли отдана, хотя ни один держатель не открыл диалог"
    st.people.add(_make.participant(1, None, _make.ADAPTER, roles=("admin",)), admin=True)
    assert held in st.seqs()


def test_without_an_adapter_the_rule_does_not_apply(st):
    st.dialog.now = None                                      # адаптера нет или бот себя не назвал
    st.people.add(_make.participant(5, None))
    seq = _to_user(st, 5)
    assert seq in st.seqs(), "без адаптера строка придержана — её некому будет отпустить"


def test_a_new_bot_holds_rows_to_those_who_wrote_only_to_the_previous_one(st):
    st.people.add(_make.participant(5, _make.ADAPTER))
    seq = _to_user(st, 5)
    assert seq in st.seqs()
    st.dialog.now = _make.OTHER_ADAPTER                      # сменили токен — другой бот
    assert seq not in st.seqs(), "строка отдана новому боту, которому участник не писал"


def test_the_terminal_is_not_under_the_rule(st):
    st.people.add(_make.participant(1, None, roles=("admin",)), admin=True)
    seq, = st.emit(CALM)
    st.act_as(_make.CLI)
    assert seq in [e.seq for e in st.api.pending().items], "терминалу придержана строка администратору"


# ── положение интерфейса установки ───────────────────────────────────────────


def test_a_server_without_telegram_keeps_events_waiting_and_mails_the_urgent_after_15_minutes(tmp_path):
    """«Настроить позже»: адаптера нет — не сбой; события ждут по срокам, срочное — письмом через 15 минут."""
    st = _make.queue_stand(tmp_path, dialog=_make.Dialog(None))
    calm, = st.emit(CALM)
    st.emit(ALARM)
    assert st.letters.sent == [], "письмо «сразу» без сбоя канала"
    st.clock.shift(minutes=16)
    st.escalate()
    assert len(st.letters.sent) == 1, "срочное на сервере без бота не ушло письмом через 15 минут"
    assert calm in st.seqs() and st.api.waiting_count() == 2, "события сервера без бота не ждут"
    st.kernel.close()


def test_a_gateway_without_dialog_or_mailer_keeps_events_for_server(tmp_path):
    st = _make.queue_stand(tmp_path, role="gateway")
    calm, = st.emit(CALM)
    alarm, = st.emit(ALARM)
    st.clock.shift(minutes=16)
    st.escalate()
    assert st.letters.sent == []
    assert {e.seq for e in st.api.forward()} == {calm, alarm}
    assert st.api.waiting_count() == 2
    st.kernel.close()
