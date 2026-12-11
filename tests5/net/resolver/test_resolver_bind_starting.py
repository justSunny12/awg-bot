"""Свой экземпляр резолвера сервера, который ещё поднимается (`starting`: запуск идёт или юнит ждёт перезапуска по
`Restart=`): замечание при старте о нём молчит, тревога такта — по прежним срокам.

После загрузки экземпляр стартует раньше, чем встанут адреса интерфейсов, падает и перезапускается, пока адрес не
появится. Цена ошибки: ложное замечание «служба не запущена» при каждой загрузке сервера; «поднимается», заглушившее
тревогу такта, — экземпляр, навсегда застрявший в перезапусках, не назван никогда; «поднимается», спрятавшее чужого
держателя, — живая беда без замечания.
"""
from __future__ import annotations

import pytest

from awgbot.agent.resolver import build as resolver_build
from awgbot.agent.resolver.bind import Problem, judge
from awgbot.proto import events as ev
from tests5.kit import FakeHost

from . import _make
from ._make import OWN

TICK = "resolver.watch"
FAIL = ev.evt_dns_bind_failed
DOWN = ev.evt_dns_resolver_down
STARTING = _make.bind_of(active=False, starting=True)
STOPPED = _make.bind_of(active=False)


def _stand(tmp_path, *binds, silent=False):
    """`silent` — режим `private`, а проба своего резолвера пользователей молчит."""
    host = FakeHost().answer("dns.users_state", _make.users_dns())
    host.answer("dns.admin_state", _make.admin_dns(installed=False, upstream=None, active=None))
    for b in binds:
        host.answer("dns.resolver_bind", b)
    return _make.resolver_stand(tmp_path, host=host, net=_make.FakeDns() if silent else _make.FakeDns(OWN),
                                settings=_make.private() if silent else None)


def _why(got):
    return got.why if isinstance(got, Problem) else got


def test_a_starting_unit_waits_for_the_start_remark_and_is_down_for_the_tick():
    assert _why(judge(STARTING, start=True)) == "wait"
    assert _why(judge(STARTING)) == "unit_inactive"


@pytest.mark.parametrize("start", [False, True])
def test_a_stopped_unit_is_down_either_way(start):
    assert _why(judge(STOPPED, start=start)) == "unit_inactive"


def test_a_starting_unit_does_not_hide_a_foreign_holder():
    b = _make.bind_of(active=False, starting=True, own=(), holders=((OWN, "pihole-FTL", "other"),))
    assert _why(judge(b, start=True)) == "taken"


def test_a_starting_unit_is_no_remark(tmp_path):
    assert _stand(tmp_path, STARTING).remarks() == ()


def test_a_silent_users_resolver_while_the_unit_starts_is_no_remark(tmp_path):
    assert _stand(tmp_path, STARTING, silent=True).remarks() == ()


def test_a_stopped_unit_is_a_remark(tmp_path):
    st = _stand(tmp_path, STOPPED)
    assert [(r.code, dict(r.data)["why"]) for r in st.remarks()] == [(resolver_build.BIND_FAILED, "unit_inactive")]


def test_a_unit_starting_for_two_ticks_raises_the_alarm_as_before(tmp_path):
    st = _stand(tmp_path, STARTING)
    st.tick(TICK)
    assert st.events.of(FAIL) == [], "первый такт беды — уже тревога"
    st.tick(TICK)
    assert [(e.variant, e.fields) for e in st.events.of(FAIL)] == [("unit_inactive", {"addresses": [OWN]})]


def test_a_silent_users_resolver_while_the_unit_starts_counts_for_the_users_alarm(tmp_path):
    """Такт пробу резолвера пользователей при поднимающемся юните не прощает — молчание за два такта — тревога."""
    st = _stand(tmp_path, STARTING, silent=True)
    st.tick(TICK)
    st.tick(TICK)
    assert [e.variant for e in st.events.of(DOWN)] == ["no_answer"]


def test_a_starting_unit_followed_by_a_bound_one_is_no_alarm(tmp_path):
    st = _stand(tmp_path, STARTING, _make.bind_of())
    st.tick(TICK)
    st.tick(TICK)
    assert st.events.of(FAIL) == []
