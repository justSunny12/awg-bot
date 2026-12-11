"""Льгота после запуска своего экземпляра резолвера сервера: первые `RESOLVER_GRACE_S` секунд «адрес не держит
никто» — «ждём»: тревога не копит такт, замечание при старте не пишется. После перезагрузки или обновления агент и
резолвер стартуют вместе, а юнит простого типа systemd считает запущенным раньше, чем dnsmasq займёт адреса.

Цена ошибки: ложное замечание при каждом старте вместе с резолвером; такт ожидания, засчитанный бедой, — тревога на
такт раньше; такт ожидания, стёрший увиденную беду, — тревога на такт позже; льгота, гасящая чужого держателя или
незапущенный юнит, прячет живую беду.
"""
from __future__ import annotations

import pytest

from awgbot.agent.resolver import build as resolver_build
from awgbot.agent.resolver.bind import Problem, judge
from awgbot.core.dns.model import RESOLVER_GRACE_S
from awgbot.proto import events as ev
from tests5.kit import FakeHost

from . import _make
from ._make import OWN

TICK = "resolver.watch"
FAIL = ev.evt_dns_bind_failed
DOWN = ev.evt_dns_resolver_down
CATCH = "10.255.53.1"
FRESH = _make.bind_of(intercept=(CATCH,), own=(OWN,), up_s=5)
LATE = _make.bind_of(intercept=(CATCH,), own=(OWN,), up_s=RESOLVER_GRACE_S + 1)


def _stand(tmp_path, *binds, silent=False):
    """`silent` — режим `private`, а проба своего резолвера пользователей молчит."""
    host = FakeHost().answer("dns.users_state", _make.users_dns())
    host.answer("dns.admin_state", _make.admin_dns(installed=False, upstream=None, active=None))
    for b in binds:
        host.answer("dns.resolver_bind", b)
    return _make.resolver_stand(tmp_path, host=host, net=_make.FakeDns() if silent else _make.FakeDns(OWN),
                                settings=_make.private() if silent else None)


def _fails(st, ticks):
    for _ in range(ticks):
        st.tick(TICK)
    return [(e.variant, e.fields) for e in st.events.of(FAIL)]


@pytest.mark.parametrize("up_s, want", [(0, "wait"), (RESOLVER_GRACE_S - 1, "wait"),
                                        (RESOLVER_GRACE_S, "not_bound"), (31, "not_bound"), (None, "not_bound")])
def test_nobody_on_the_address_waits_only_inside_the_grace(up_s, want):
    got = judge(_make.bind_of(intercept=(CATCH,), own=(OWN,), up_s=up_s))
    assert (got.why if isinstance(got, Problem) else got) == want, got


@pytest.mark.parametrize("b, why", [
    (_make.bind_of(own=(), holders=((OWN, "pihole-FTL", "other"),), up_s=5), "taken"),
    (_make.bind_of(own=(), holders=((OWN, "dnsmasq", "system_dnsmasq"),), up_s=5), "system_dnsmasq"),
    (_make.bind_of(own=(), holders=((OWN, "dnsmasq", "system_dnsmasq"),), host_dns=True, up_s=5), "host_dns"),
    (_make.bind_of(active=False, up_s=5), "unit_inactive"),
])
def test_the_grace_does_not_hide_a_holder_or_a_stopped_unit(b, why):
    got = judge(b)
    assert isinstance(got, Problem) and got.why == why, got


def test_inside_the_grace_no_tick_is_counted_and_no_remark_is_written(tmp_path):
    st = _stand(tmp_path, FRESH)
    assert _fails(st, 3) == [] and st.remarks() == ()


def test_the_first_late_tick_after_the_grace_is_the_first_tick_of_the_trouble(tmp_path):
    st = _stand(tmp_path, FRESH, LATE)
    assert _fails(st, 2) == [], "такт льготы засчитан бедой"
    assert _fails(st, 1) == [("not_bound", {"addresses": [CATCH]})]


def test_a_grace_tick_does_not_erase_the_trouble_seen_before(tmp_path):
    st = _stand(tmp_path, LATE, FRESH, LATE)
    assert _fails(st, 3) == [("not_bound", {"addresses": [CATCH]})], "такт льготы стёр увиденную беду"


def test_after_the_grace_the_remark_is_written(tmp_path):
    st = _stand(tmp_path, LATE)
    assert [(r.code, dict(r.data)["why"]) for r in st.remarks()] == [(resolver_build.BIND_FAILED, "not_bound")]


def test_a_foreign_holder_inside_the_grace_is_a_remark(tmp_path):
    st = _stand(tmp_path, _make.bind_of(own=(), holders=((OWN, "pihole-FTL", "other"),), up_s=5))
    assert [dict(r.data)["why"] for r in st.remarks()] == ["taken"]


# ── проба резолвера пользователей в льготе ───────────────────────────────────

def test_inside_the_grace_the_silent_users_resolver_is_no_remark(tmp_path):
    st = _stand(tmp_path, FRESH, silent=True)
    assert st.remarks() == ()


def test_after_the_grace_the_silent_users_resolver_is_a_remark(tmp_path):
    st = _stand(tmp_path, LATE, silent=True)
    assert resolver_build.USERS_SILENT in [r.code for r in st.remarks()]


def test_a_silent_probe_inside_the_grace_is_not_a_tick_of_the_users_alarm(tmp_path):
    st = _stand(tmp_path, FRESH, LATE, silent=True)
    for _ in range(2):
        st.tick(TICK)
    assert st.events.of(DOWN) == [], "такт пробы в льготе засчитан молчанием"
    st.tick(TICK)
    assert [e.variant for e in st.events.of(DOWN)] == ["no_answer"]


def test_one_read_of_the_binding_per_tick_and_per_remarks(tmp_path):
    st = _stand(tmp_path, FRESH, silent=True)
    st.tick(TICK)
    st.remarks()
    assert st.fakehost.ops().count("dns.resolver_bind") == 2, st.fakehost.ops()
