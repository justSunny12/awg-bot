"""Терминал как подписчик очереди: `ack` с подписчиком `cli`.

Цена ошибки: администратор в терминале подтверждает чужие события, и пользователь их не получает; терминал
называет адресата недоставимым и событие снимается.
"""
from __future__ import annotations

import pytest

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
