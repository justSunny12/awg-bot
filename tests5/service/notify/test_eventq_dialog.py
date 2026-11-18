"""Правило «диалог открыт» и положение интерфейса установки (порты `Dialog`, `Presence`).

Цена ошибки: строку участнику, который ещё не писал нынешнему боту, бот шлёт в никуда, Telegram
отказывает, и сообщение считается сказанным — человек его не увидит никогда; после первого
обращения к боту ждущие сообщения не приходят; сервер без настроенного Telegram считает
отсутствие бота сбоем и не копит уведомления; шлюз без бота копит события, которые некому забрать,
и не шлёт письмо о срочном.
"""
from __future__ import annotations

import threading

import pytest

from awgbot.proto.eventq import To

from . import _make

MOVED = "evt_migration_device_moved"             # пользователю
CODE = "evt_reserveQuorum_code_wrong"            # администратору и администратору второго сервера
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


def test_the_rule_of_another_role_is_its_own_holders(st):
    st.people.add(_make.participant(9, None, roles=("peer_admin",)), peer_admin=True)
    mine, theirs = st.emit(CODE, "", {"left": 2}, to=[To("admin"), To("peer_admin")])
    got = st.seqs()
    assert mine in got and theirs not in got, "правило роли посчитано по чужим держателям"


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

def test_the_server_presence_always_has_its_own_channel():
    p = _make.eventq_always()
    assert (p.own(), p.absent()) == (True, False), "у сервера отсутствие бота считается «интерфейса нет»"


def test_a_server_without_telegram_keeps_events_waiting_and_mails_the_urgent_after_15_minutes(tmp_path):
    """«Настроить позже»: адаптера нет — не сбой; события ждут по срокам, срочное — письмом через 15 минут."""
    st = _make.queue_stand(tmp_path, presence=_make.Presence(own=True, absent=False), dialog=_make.Dialog(None))
    calm, = st.emit(CALM)
    st.emit(ALARM)
    assert st.letters.sent == [], "письмо «сразу» без сбоя канала"
    st.clock.shift(minutes=16)
    st.escalate()
    assert len(st.letters.sent) == 1, "срочное на сервере без бота не ушло письмом через 15 минут"
    assert calm in st.seqs() and st.api.waiting_count() == 2, "события сервера без бота не ждут"
    st.kernel.close()


def test_without_an_interface_events_do_not_wait_and_mail_now_goes_at_the_issue(tmp_path):
    """Шлюз без бота: письмом — только записи с письмом «сразу», при выпуске; остальное не ждёт."""
    st = _make.queue_stand(tmp_path, role="gateway", presence=_make.Presence(own=False, absent=True),
                           dialog=_make.Dialog(None))
    st.emit(CALM)
    st.emit(ALARM)
    assert len(st.letters.sent) == 1, "запись с письмом «сразу» не ушла письмом при выпуске"
    assert st.letters.sent[0][2] is True, "письмо шлюза без бота говорит о Telegram"
    assert st.seqs() == [] and st.api.waiting_count() == 0, "у шлюза без бота события ждут прочтения"
    st.clock.shift(hours=1)
    st.escalate()
    assert len(st.letters.sent) == 1, "эскалация по сроку при интерфейсе, которого нет"
    st.kernel.close()


def test_a_gateway_with_a_bot_before_start_keeps_events_waiting(tmp_path):
    st = _make.queue_stand(tmp_path, role="gateway", presence=_make.Presence(own=False, absent=False),
                           dialog=_make.Dialog(None))
    seq, = st.emit(CALM)
    assert seq in st.seqs() and st.api.waiting_count() == 1, "шлюз с ботом до /start: события обязаны ждать"
    st.kernel.close()


def test_the_presence_is_asked_at_each_issue(tmp_path):
    st = _make.queue_stand(tmp_path, role="gateway", presence=_make.Presence(own=False, absent=False),
                           dialog=_make.Dialog(None))
    first, = st.emit(CALM)
    st.presence.is_absent = True                               # бота шлюза выключили
    st.emit(ALARM)
    assert len(st.letters.sent) == 1, "положение интерфейса прочитано один раз на старте, а не при выпуске"
    st.kernel.close()


def test_the_letter_port_of_a_role_without_a_mailbox_sends_nothing():
    m = _make.eventq_nomail()
    assert m.alert("DUMMY", "", False) is False, "«письма нет» ответило «ушло»"
