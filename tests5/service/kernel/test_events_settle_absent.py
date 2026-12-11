"""Приём исхода от канала не зависит от положения интерфейса: адаптер выключили после выдачи — исход принимается.

Цена ошибки: строка, выданная боту до выключения адаптера, не принимается, бот снимает её из своего журнала
отправленного, а после включения она уходит человеку второй раз.
"""
from __future__ import annotations

import pytest

from tests5.service.notify import _make

RESULT = "evt_gateway_link_keys_failed"


@pytest.fixture
def st(tmp_path):
    stand = _make.queue_stand(tmp_path)
    admin = _make.participant(1, _make.ADAPTER, _make.ADAPTER, roles=("admin",))
    stand.people.add(admin, admin=True)
    yield stand
    stand.kernel.close()


def test_a_row_given_before_the_adapter_went_away_is_accepted_and_not_given_again(st):
    st.emit(RESULT)
    (event,) = st.api.wait("telegram", timeout_s=0).events
    st.presence.is_own = False                      # адаптер выключен: своего канала нет
    assert st.api.ack("telegram", [event.seq]) == 1, "исход выданной строки не принят при выключенном адаптере"
    st.presence.is_own = True
    assert st.api.wait("telegram", timeout_s=0).events == (), "принятая строка выдана второй раз"
