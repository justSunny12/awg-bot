"""Привязка своего экземпляра резолвера по факту (`dns.resolver_bind`) в такте `resolver.watch` и в замечаниях при
старте: судятся все адреса экземпляра — резолвера пользователей и перехвата — в любом режиме выдачи.

Цена ошибки: порт перехвата держит системный dnsmasq, а монитор молчит, потому что режим `public` или юнит «active»
(пользователи с чужим резолвером в конфиге без DNS, проба отвечает «жив»); тревога без команды выключения системной
службы — администратор не знает, что делать; монитор сам выключает чужую службу; тревога каждым тактом или с
первого такта перезапуска экземпляра; два слова об одном незапущенном юните; замечание при старте молчит о беде.
"""
from __future__ import annotations

from datetime import timezone

from awgbot.agent.resolver import build as resolver_build
from awgbot.proto import events as ev
from awgbot.render import dns as render_dns
from awgbot.render import events as render_events
from tests5.kit import FakeHost

from . import _make
from ._make import OWN

TICK = "resolver.watch"
FAIL, BACK = ev.evt_dns_bind_failed, ev.evt_dns_bind_restored
CATCH = "10.255.53.1"
ALLA = "0.0.0.0"
SYS = (("0.0.0.0", "dnsmasq", "system_dnsmasq"),)
READS = ("dns.users_state", "dns.admin_state", "dns.resolver_bind")


def _host(*binds, users_active=True):
    host = FakeHost().answer("dns.users_state", _make.users_dns(active=users_active))
    host.answer("dns.admin_state", _make.admin_dns(installed=False, upstream=None, active=None))
    for b in binds:
        host.answer("dns.resolver_bind", b)
    return host


def _stand(tmp_path, *binds, settings=None):
    return _make.resolver_stand(tmp_path, host=_host(*binds), settings=settings, net=_make.FakeDns(OWN))


def _ticks(st, n):
    for _ in range(n):
        st.tick(TICK)


def _bind(st):
    return [(e.kind, e.variant, e.fields) for e in st.events.of(FAIL) + st.events.of(BACK)]


# ── вердикт ──────────────────────────────────────────────────────────────────

def test_a_foreign_holder_of_the_users_address_is_named_though_the_unit_is_active(tmp_path):
    st = _stand(tmp_path, _make.bind_of(own=(), holders=((OWN, "pihole-FTL", "other"),)), settings=_make.private())
    _ticks(st, 2)
    assert _bind(st) == [(FAIL, "taken", {"addresses": [OWN], "proc": "pihole-FTL"})]


def test_the_intercept_is_judged_without_the_users_resolver_in_the_public_mode(tmp_path):
    st = _stand(tmp_path, _make.bind_of(users=(), intercept=(CATCH,), own=(), holders=SYS))
    _ticks(st, 2)
    assert _bind(st) == [(FAIL, "system_dnsmasq", {"addresses": [CATCH], "proc": "dnsmasq"})]


def test_the_system_dnsmasq_is_only_named_never_stopped(tmp_path):
    st = _stand(tmp_path, _make.bind_of(intercept=(CATCH,), own=(OWN,), holders=SYS))
    _ticks(st, 3)
    assert _bind(st) == [(FAIL, "system_dnsmasq", {"addresses": [CATCH], "proc": "dnsmasq"})]
    assert [op for op in st.fakehost.ops() if op not in READS] == [], "монитор что-то менял на хосте"


def test_a_holder_without_a_name_is_taken_without_proc(tmp_path):
    st = _stand(tmp_path, _make.bind_of(own=(), holders=((OWN, None, None),)))
    _ticks(st, 2)
    assert _bind(st) == [(FAIL, "taken", {"addresses": [OWN]})]


def test_nobody_on_the_address_with_the_unit_running_is_not_bound_on_the_second_tick(tmp_path):
    st = _stand(tmp_path, _make.bind_of(intercept=(CATCH,), own=(OWN,)))
    st.tick(TICK)
    assert _bind(st) == [], "тревога с первого такта"
    _ticks(st, 2)
    assert _bind(st) == [(FAIL, "not_bound", {"addresses": [CATCH]})]
    assert [op for op in st.fakehost.ops() if op not in READS] == [], "монитор перезапускал юнит"


def test_a_foreign_holder_is_named_while_the_own_unit_restarts(tmp_path):
    st = _stand(tmp_path, _make.bind_of(active=False, users=(), intercept=(CATCH,), holders=SYS))
    _ticks(st, 2)
    assert _bind(st) == [(FAIL, "system_dnsmasq", {"addresses": [CATCH], "proc": "dnsmasq"})]


def test_a_holder_in_the_own_unit_group_is_the_own_instance(tmp_path):
    st = _stand(tmp_path, _make.bind_of(intercept=(CATCH,), own=(), holders=((OWN, "dnsmasq", "own_unit"),
                                                                             (CATCH, "dnsmasq", "own_unit"))))
    _ticks(st, 3)
    assert _bind(st) == []


def test_the_system_dnsmasq_serving_the_server_itself_is_host_dns(tmp_path):
    st = _stand(tmp_path, _make.bind_of(users=(), intercept=(CATCH,), own=(), holders=SYS, host_dns=True))
    _ticks(st, 2)
    assert _bind(st) == [(FAIL, "host_dns", {"addresses": [CATCH], "proc": "dnsmasq"})]


def test_a_stopped_unit_is_an_alarm_in_the_public_mode(tmp_path):
    st = _stand(tmp_path, _make.bind_of(active=False, users=(), intercept=(CATCH,)))
    _ticks(st, 2)
    assert _bind(st) == [(FAIL, "unit_inactive", {"addresses": [CATCH]})]


def test_a_silent_systemd_is_not_an_alarm(tmp_path):
    st = _stand(tmp_path, _make.bind_of(active=None, intercept=(CATCH,)))
    _ticks(st, 3)
    assert _bind(st) == []


def test_a_refused_read_is_unknown_not_an_alarm(tmp_path):
    host = _host()
    host.refuse("dns.resolver_bind", "failed", why="exit")
    st = _make.resolver_stand(tmp_path, host=host, net=_make.FakeDns(OWN))
    _ticks(st, 3)
    assert _bind(st) == []


def test_a_stopped_unit_already_told_by_the_users_alarm_is_not_a_second_word(tmp_path):
    host = _host(_make.bind_of(active=False), users_active=False)
    st = _make.resolver_stand(tmp_path, host=host, settings=_make.private())
    _ticks(st, 4)
    assert st.events.kinds() == [(ev.evt_dns_resolver_down, "unit_inactive")], st.events.kinds()


def test_the_users_alarm_said_as_no_answer_does_not_hide_the_stopped_unit(tmp_path):
    st = _make.resolver_stand(tmp_path, host=_host(_make.bind_of(active=False)), settings=_make.private())
    _ticks(st, 2)
    assert st.events.kinds() == [(ev.evt_dns_resolver_down, "no_answer"), (FAIL, "unit_inactive")]


def test_the_users_alarm_does_not_hide_the_stopped_unit_on_the_intercept_address(tmp_path):
    host = _host(_make.bind_of(active=False, intercept=(CATCH,)), users_active=False)
    st = _make.resolver_stand(tmp_path, host=host, settings=_make.private())
    _ticks(st, 2)
    assert st.events.kinds() == [(ev.evt_dns_resolver_down, "unit_inactive"), (FAIL, "unit_inactive")]
    assert st.events.of(FAIL)[0].fields == {"addresses": [OWN, CATCH]}


def test_a_users_alarm_left_from_the_private_mode_is_dropped_in_public_and_hides_nothing(tmp_path):
    host = _host(_make.bind_of(), _make.bind_of(), _make.bind_of(active=False), users_active=False)
    st = _make.resolver_stand(tmp_path, host=host, settings=_make.private())
    _ticks(st, 2)
    assert st.events.kinds() == [(ev.evt_dns_resolver_down, "unit_inactive")]
    st.conf.put(_make.resolver_model.DNS1, "1.1.1.1")
    st.tick(TICK)
    assert [t for t, _ in st.events.withdrawn] == ["dns_resolver"], "сказанное в private не снято"
    _ticks(st, 2)
    assert st.events.kinds()[-1] == (FAIL, "unit_inactive"), st.events.kinds()


# ── повтор и восстановление ──────────────────────────────────────────────────

def test_the_alarm_comes_on_the_second_tick_and_is_not_repeated(tmp_path):
    st = _stand(tmp_path, _make.bind_of(own=(), holders=((OWN, "pihole-FTL", "other"),)))
    st.tick(TICK)
    assert _bind(st) == [], "тревога с первого такта"
    _ticks(st, 4)
    assert [k for k, _, _ in _bind(st)] == [FAIL], "тревога повторяется тактами"


def test_one_tick_of_restart_is_no_alarm(tmp_path):
    st = _stand(tmp_path, _make.bind_of(active=False), _make.bind_of())
    _ticks(st, 3)
    assert _bind(st) == []


def test_a_new_holder_is_a_new_word_and_recovery_is_one_word(tmp_path):
    one = _make.bind_of(own=(), holders=((OWN, "pihole-FTL", "other"),))
    two = _make.bind_of(own=(), holders=((OWN, "named", "other"),))
    st = _stand(tmp_path, one, one, two, two, _make.bind_of())
    _ticks(st, 7)
    assert [(k, f.get("proc")) for k, _, f in _bind(st)] == [(FAIL, "pihole-FTL"), (FAIL, "named"), (BACK, None)]
    assert st.events.of(BACK)[0].fields == {"addresses": [OWN]}


def test_a_new_address_of_the_same_trouble_is_a_new_word(tmp_path):
    one = _make.bind_of(own=(), holders=((ALLA, "pihole-FTL", "other"),))
    two = _make.bind_of(intercept=(CATCH,), own=(), holders=((ALLA, "pihole-FTL", "other"),))
    st = _stand(tmp_path, one, one, two, two)
    _ticks(st, 5)
    assert [f["addresses"] for _, _, f in _bind(st)] == [[OWN], [OWN, CATCH]]


def test_addresses_gone_after_the_alarm_withdraw_it_without_words(tmp_path):
    down = _make.bind_of(active=False, users=(), intercept=(CATCH,))
    st = _stand(tmp_path, down, down, _make.bind_of(active=False, users=()))
    _ticks(st, 4)
    assert [k for k, _, _ in _bind(st)] == [FAIL]
    assert [t for t, _ in st.events.withdrawn] == ["dns_bind"]


# ── замечание при старте ─────────────────────────────────────────────────────

def test_the_start_remark_names_the_same_fact(tmp_path):
    st = _stand(tmp_path, _make.bind_of(users=(), intercept=(CATCH,), own=(), holders=SYS))
    got = [(r.code, r.rank, dict(r.data)) for r in st.remarks()]
    assert got == [(resolver_build.BIND_FAILED, resolver_build.BIND_FAILED_RANK,
                    {"why": "system_dnsmasq", "addrs": CATCH, "proc": "dnsmasq"})]


def test_no_remark_while_the_own_instance_holds_its_addresses(tmp_path):
    st = _stand(tmp_path, _make.bind_of(intercept=(CATCH,)))
    assert st.remarks() == ()


def test_a_stopped_unit_named_by_the_silent_resolver_remark_is_one_remark(tmp_path):
    host = _host(_make.bind_of(active=False), users_active=False)
    st = _make.resolver_stand(tmp_path, host=host, settings=_make.private())
    assert [r.code for r in st.remarks()] == [resolver_build.USERS_SILENT]


# ── слова ────────────────────────────────────────────────────────────────────

def _shown(variant, fields):
    tmpl = render_events.find(FAIL, variant, "admin")
    assert tmpl is not None
    return tmpl.marked(fields, timezone.utc)


def test_the_system_dnsmasq_alarm_carries_the_command_to_disable_it_and_the_others_do_not():
    fields = {"addresses": [CATCH], "proc": "dnsmasq"}
    assert render_dns.SYSTEM_DNSMASQ_OFF_CMD in _shown("system_dnsmasq", fields)
    for variant in ("taken", "host_dns"):
        assert render_dns.SYSTEM_DNSMASQ_OFF_CMD not in _shown(variant, fields), variant
    for variant in ("unit_inactive", "not_bound"):
        assert render_dns.SYSTEM_DNSMASQ_OFF_CMD not in _shown(variant, {"addresses": [CATCH]}), variant


def test_the_not_bound_alarm_names_the_restart_command():
    assert render_dns.RESTART_CMD in _shown("not_bound", {"addresses": [CATCH]})


def test_a_dead_instance_is_mailed_like_the_silent_users_resolver():
    from datetime import timedelta
    from awgbot.proto.events_load import load
    record = load()[FAIL]
    for variant in ("unit_inactive", "not_bound"):
        got = record.resolved(variant)
        assert (got.escalate, got.mail_now) == (timedelta(minutes=15), True), variant


def test_the_holder_name_and_address_are_in_the_words_escaped():
    got = _shown("taken", {"addresses": [OWN], "proc": "a<b>"})
    assert OWN in got and "a&lt;b&gt;" in got and "a<b>" not in got
