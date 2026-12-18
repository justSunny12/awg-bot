"""Подписчик `server` очереди шлюза: чтение `forward` и исход строки от `gw.notes` (`ack` с подписчиком `server`).

Цена ошибки: после простоя серверу уходит сводка вместо событий (сервер разбирает строки по одной); строки шлюза
ждут открытого диалога с ботом, которого у шлюза нет; новое событие ждёт срока опроса вместо побудки; клиент провода
(бот) называет исход строки за сервер — строка подтверждена, а сервер её не видел.
"""
from __future__ import annotations

import threading

import pytest

from awgbot.agent.notify.eventq import api as eventq_api
from awgbot.proto import events_load
from awgbot.proto.errors import ApiError
from awgbot.proto.eventq import To

from . import _make
from .test_eventq_delivery import Watched

SWITCHED = "evt_gateway_link_keys_switched"     # модуль gw.rekey: несрочное, без полей, сутки
SOON = "evt_subscription_expires_soon"          # адресаты — и участники, не только администратор


@pytest.fixture
def st(tmp_path):
    stand = _make.queue_stand(tmp_path, role="gateway")
    stand.act_as(None)                          # модуль своего процесса: актора провода нет
    yield stand
    stand.kernel.close()


def test_forward_gives_rows_to_the_administrator_by_number_without_digest_or_dialog_rule(st):
    """Пауза дольше порога сводки, строк больше
    порога — `forward` отдаёт все по одной; строки участнику не отдаёт."""
    seqs = [st.emit(SWITCHED)[0] for _ in range(12)]
    st.emit(SOON, "plain", events_load.catalog()[SOON].sample("plain"), to=[To("user", 3)])
    st.clock.shift(minutes=30)
    assert [e.seq for e in st.api.forward()] == seqs
    assert set(st.seqs()) >= set(seqs), "без адаптера правило диалога не должно удерживать строки"
    assert [e.seq for e in st.api.forward(after=seqs[4])] == seqs[5:]


def test_forward_gives_no_more_than_a_page_and_the_next_page_after_it(st):
    seqs = [st.emit(SWITCHED)[0] for _ in range(eventq_api.PAGE + 3)]
    first = st.api.forward()
    assert [e.seq for e in first] == seqs[:eventq_api.PAGE]
    assert [e.seq for e in st.api.forward(after=first[-1].seq)] == seqs[eventq_api.PAGE:]


def test_forward_marks_a_silenced_row_quiet_and_skips_an_expired_one(st):
    loud, = st.emit(SWITCHED)
    hushed, = st.emit("evt_gateway_uplink_down", quiet=True)              # без срока
    assert [(e.seq, e.quiet) for e in st.api.forward()] == [(loud, False), (hushed, True)]
    st.clock.shift(hours=25)
    assert [e.seq for e in st.api.forward()] == [hushed], "строка, чей срок вышел, отдана"


def test_forward_waits_for_a_new_row_and_ends_on_its_issue(st):
    old, = st.emit(SWITCHED)
    cond = Watched()
    st.queue._ring._cond = cond
    got: list[object] = []
    waiter = threading.Thread(target=lambda: got.append(st.api.forward(after=old, timeout_s=25)), daemon=True)
    waiter.start()
    assert cond.waiting.wait(timeout=10), "ожидание не началось"
    new, = st.emit(SWITCHED)
    waiter.join(timeout=5)
    assert not waiter.is_alive(), "новая строка не разбудила ожидание"
    assert [e.seq for e in got[0]] == [new]                 # type: ignore[union-attr]


def test_forward_with_nothing_newer_answers_by_its_term(st):
    old, = st.emit(SWITCHED)
    assert st.api.forward(after=old) == []
    assert [e.seq for e in st.api.forward(after=0)] == [old]


def test_forward_whose_wait_ends_by_its_term_does_not_read_the_queue_again(st, monkeypatch):
    """Ожидание кончилось по сроку, без повода — строк не прибавилось: второе чтение очереди лишнее (поток шлюза зовёт
    `forward` в покое раз в полминуты)."""
    old, = st.emit(SWITCHED)
    reads: list[int] = []
    real = st.queue.pending
    monkeypatch.setattr(st.queue, "pending", lambda *a, **k: reads.append(1) or real(*a, **k))
    monkeypatch.setattr(st.queue, "wait", lambda seconds, *, since: False)
    assert st.api.forward(after=old, timeout_s=1) == []
    assert len(reads) == 1, f"после ожидания по сроку очередь прочитана снова: {len(reads)}"


def test_the_server_subscriber_settles_a_row_with_the_owner_action(st):
    """Исход подписчика `server` — тот же путь, что у бота: строка подтверждена им и действие владельца исполнено."""
    ran: list[int] = []
    from awgbot.agent.kernel.events import Ack
    st.queue.on_ack("updates.rolled_told", Ack(lambda row: ran.append(row.seq)))
    fields = events_load.catalog()["evt_softwareUpdate_rolled_back"].sample()
    a, = st.emit("evt_softwareUpdate_rolled_back", "", fields)
    assert st.api.ack("server", [a]) == 1 and ran == [a]
    assert st.queue._outbox.get(a).acked_by == "server"
    assert st.api.forward() == []


def test_a_client_of_the_wire_may_not_name_the_server_subscriber(st):
    a, = st.emit(SWITCHED)
    for actor in (_make.BOT, _make.CLI):
        st.act_as(actor)
        with pytest.raises(ApiError) as e:
            st.api.ack("server", [a])
        assert (e.value.name, e.value.data.get("why")) == ("invalid", "channel")
    st.act_as(None)
    assert [x.seq for x in st.api.forward()] == [a], "отказанный исход тронул строку"


def test_forward_is_the_gateway_s_only():
    assert "forward" in eventq_api.SERVED["gateway"] and "forward" not in eventq_api.SERVED["server"]


def test_the_gateway_has_no_local_chat_subscriber_operations():
    assert {"wait", "waiting", "withdraw"} <= eventq_api.SERVED["server"]
    assert not {"wait", "waiting", "withdraw"} & eventq_api.SERVED["gateway"]
