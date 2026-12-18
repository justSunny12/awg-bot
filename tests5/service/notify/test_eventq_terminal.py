"""Терминал как подписчик очереди: `recent`, `pending`, `ack` с подписчиком `cli`; счётчик `waiting_count`.

Цена ошибки: администратор в терминале видит чужие события или подтверждает их, и пользователь их
не получает; терминал показывает уже вышедшее по сроку; подтверждение показа не исполняет действие
«после доставки» и уведомление приходит ещё раз в чат; снимок шлюза врёт о непрочитанном.
"""
from __future__ import annotations

import pytest

from awgbot.agent.kernel.clock import STORE_TZ
from awgbot.agent.notify.eventq import _text
from awgbot.proto.errors import ApiError
from awgbot.proto.eventq import To

from . import _make

RESULT = "evt_gateway_link_keys_failed"
MOVED = "evt_migration_device_moved"
DEVICE = {"id": 40, "name": "Ноутбук"}


@pytest.fixture
def st(tmp_path):
    stand = _make.queue_stand(tmp_path)
    stand.people.add(_make.participant(1, _make.ADAPTER, roles=("admin",)), admin=True)
    stand.people.add(_make.participant(5, _make.ADAPTER))
    stand.act_as(_make.CLI)
    yield stand
    stand.kernel.close()


def test_pending_shows_only_the_administrator_events_and_not_the_lapsed(st):
    mine, = st.emit(RESULT)
    st.emit(MOVED, "", {"device": DEVICE}, to=[To("user", 5)])
    got = st.api.pending()
    assert [e.seq for e in got.items] == [mine] and got.more == 0, "терминалу показано чужое событие"
    assert got.items[0].text.strip(), "строка терминала без простой формы события"
    st.clock.shift(days=2)
    assert st.api.pending().items == (), "терминал показывает вышедшее по сроку"


def test_the_terminal_confirms_only_delivered_and_only_the_administrator_rows(st):
    mine, = st.emit(RESULT)
    theirs, = st.emit(MOVED, "", {"device": DEVICE}, to=[To("user", 5)])
    assert st.api.ack("cli", [mine, theirs]) == 1, "терминал подтвердил чужое событие"
    st.act_as(_make.BOT)
    assert theirs in st.seqs(), "чужое событие снято подтверждением терминала"


def test_the_terminal_does_not_name_failures(st):
    seq, = st.emit(RESULT)
    assert st.api.ack("cli", [seq], "failed_other") == 0, "терминал назвал адресата недоставимым"
    st.act_as(_make.BOT)
    assert seq in st.seqs()


def test_recent_gives_the_last_events_with_outcomes_and_filters(st):
    a, = st.emit(RESULT)
    b, = st.emit(MOVED, "", {"device": DEVICE}, to=[To("user", 5)])
    st.api.ack("cli", [a])
    rows = {e.seq: e for e in st.api.recent(10)}
    assert rows[a].state == "acked" and rows[a].by == "cli" and rows[b].state == "new"
    assert [e.seq for e in st.api.recent(10, before=b)] == [a]
    assert [e.seq for e in st.api.recent(1)] == [b], "последние — не по порядку выпуска"
    assert [e.seq for e in st.api.recent(10, area="migration")] == [b]


def test_recent_of_an_unknown_area_is_refused(st):
    with pytest.raises(ApiError) as e:
        st.api.recent(10, area="nosuch")
    assert (e.value.name, e.value.data.get("why")) == ("failed", "area")


def test_the_waiting_count_is_the_administrator_events_within_their_term(st):
    st.emit(RESULT)
    st.emit(RESULT)
    st.emit(MOVED, "", {"device": DEVICE}, to=[To("user", 5)])
    assert st.api.waiting_count() == 2
    st.clock.shift(days=2)
    assert st.api.waiting_count() == 0, "в счёте непрочитанного — вышедшее по сроку"


def test_a_terminal_line_is_in_the_display_zone_like_the_letter(tmp_path):
    stand = _make.queue_stand(tmp_path, tz="Asia/Yekaterinburg")
    try:
        stand.people.add(_make.participant(1, _make.ADAPTER, roles=("admin",)), admin=True)
        stand.act_as(_make.CLI)
        stand.emit("evt_backup_restore_done", "", {"at": "2026-01-15T12:00:00+03:00", "gateways": [], "labels": [],
                                                    "cases": ["restored"], "lost_devices": [], "lost_profiles": [],
                                                    "lost_addresses": []})
        entry, = stand.api.pending().items
        row, = stand.queue.pending()
        assert entry.text == _text.Plain(_text.zone("Asia/Yekaterinburg"))(row), "строка терминала не в поясе показа"
        assert entry.text != _text.Plain(STORE_TZ)(row), "момент строки не зависит от пояса — проверка пустая"
    finally:
        stand.kernel.close()
