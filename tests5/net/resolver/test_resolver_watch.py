"""Такт `resolver.watch` и шаг старта `resolver.dropin`: проба своих резолверов, тревога «со второго такта»,
восстановление одним словом, предложение перейти на свой резолвер.

Цена ошибки: одна потерянная проба поднимает срочную тревогу «у пользователей нет DNS» со звуком и письмом;
тревога повторяется каждым тактом; резолвер в режиме `public` проверяется и тревожит, хотя людям он не нужен;
предложение перехода приходит при каждом старте.
"""
from __future__ import annotations

from awgbot.agent.resolver import model as resolver_model
from awgbot.core.model import Ran
from tests5.kit import FakeHost

from . import _make
from ._make import OWN

TICK = "resolver.watch"
DOWN, BACK = "evt_dns_resolver_down", "evt_dns_resolver_restored"
ADOWN, ABACK = "evt_dns_admin_resolver_down", "evt_dns_admin_resolver_restored"
OFFER = "evt_dns_private_offered"


def _ticks(st, n):
    for _ in range(n):
        st.tick(TICK)


def _users(st):
    return [k for k in st.events.kinds() if k[0] in (DOWN, BACK)]


def test_the_alarm_comes_on_the_second_silent_tick_in_a_row_and_once(tmp_path):
    st = _make.resolver_stand(tmp_path, settings=_make.private())
    st.tick(TICK)
    assert _users(st) == [], "тревога с первой молчащей пробы"
    _ticks(st, 3)
    assert _users(st) == [(DOWN, "no_answer")], "тревога не со второго такта или повторилась"
    assert st.events.of(DOWN)[0].fields == {"addresses": [OWN]}


def test_the_hint_is_unit_inactive_when_the_unit_is_known_to_be_down(tmp_path):
    host = FakeHost().answer("dns.users_state", _make.users_dns(active=False))
    host.answer("dns.admin_state", _make.admin_dns(installed=False, upstream=None))
    st = _make.resolver_stand(tmp_path, host=host, settings=_make.private())
    _ticks(st, 2)
    assert _users(st) == [(DOWN, "unit_inactive")]


def test_one_silent_tick_then_an_answer_is_no_alarm_and_no_recovery(tmp_path):
    st = _make.resolver_stand(tmp_path, settings=_make.private())
    st.tick(TICK)
    st.net.up.add(OWN)
    _ticks(st, 2)
    assert _users(st) == [], "одна потерянная проба дала слово"


def test_recovery_after_the_alarm_is_one_word(tmp_path):
    st = _make.resolver_stand(tmp_path, settings=_make.private())
    _ticks(st, 2)
    st.net.up.add(OWN)
    _ticks(st, 3)
    assert _users(st) == [(DOWN, "no_answer"), (BACK, "")], "восстановление сказано не одним словом"
    assert st.events.of(BACK)[0].fields == {"addresses": [OWN]}


def test_a_public_resolver_is_not_probed(tmp_path):
    st = _make.resolver_stand(tmp_path)
    _ticks(st, 3)
    assert OWN not in st.net.addrs() and "1.1.1.1" not in st.net.addrs(), "публичный режим проверяется"
    assert _users(st) == []


def test_one_address_in_both_fields_is_probed_once_per_tick(tmp_path):
    st = _make.resolver_stand(tmp_path, settings=_make.private(), net=_make.FakeDns(OWN))
    st.tick(TICK)
    assert st.net.addrs().count(OWN) == 1, "один адрес в обоих полях спрошен дважды"


def test_the_admin_resolver_is_probed_only_while_installed(tmp_path):
    st = _make.resolver_stand(tmp_path, net=_make.FakeDns(OWN))
    _ticks(st, 2)
    assert resolver_model.ADMIN_DEFAULT not in st.net.addrs(), "непоставленный резолвер администратора проверяется"


def test_the_admin_resolver_alarm_on_the_second_silence_names_its_address(tmp_path):
    host = FakeHost().answer("dns.users_state", _make.users_dns())
    host.answer("dns.admin_state", _make.admin_dns())
    st = _make.resolver_stand(tmp_path, host=host, settings=_make.private(), net=_make.FakeDns(OWN))
    st.tick(TICK)
    assert st.events.of(ADOWN) == []
    st.tick(TICK)
    assert [(e.kind, e.fields) for e in st.events.of(ADOWN)] == [(ADOWN, {"address": resolver_model.ADMIN_DEFAULT})]


def test_the_admin_alarm_actions_are_declared(tmp_path):
    st = _make.resolver_stand(tmp_path)
    assert {"resolver.admin_alert_armed", "resolver.admin_alert_disarmed"} <= set(st.built.acks)


# ── шаг старта ───────────────────────────────────────────────────────────────

def test_the_dropin_is_brought_to_the_shipped_version_when_the_resolver_is_installed(tmp_path):
    host = FakeHost().answer("dns.users_state", _make.users_dns())
    host.answer("dns.admin_state", _make.admin_dns(installed=False, upstream=None))
    _make.started(host, "dns.users_dropin")
    _make.job_done(host, "unit")
    host.answer("dns.admin_ensure", Ran(end="ok", how="done"))         # следующий шаг старта — резолвер администратора
    st = _make.resolver_stand(tmp_path, host=host, settings=_make.private())
    assert "resolver.dropin" in st.start()
    assert len(host.calls_of("dns.users_dropin")) == 1


def test_no_dropin_without_the_resolver(tmp_path):
    host = FakeHost().answer("dns.users_state", _make.users_dns(installed=False, listen=()))
    host.answer("dns.admin_state", _make.admin_dns(installed=False, upstream=None))
    st = _make.resolver_stand(tmp_path, host=host, settings=_make.private())
    st.start()
    assert host.calls_of("dns.users_dropin") == [], "дополнение юнита ставится без резолвера"


def test_the_offer_is_said_at_start_while_due_and_names_the_own_address(tmp_path):
    host = FakeHost().answer("dns.users_state", _make.users_dns(installed=False, listen=()))
    host.answer("dns.admin_state", _make.admin_dns(installed=False, upstream=None))
    st = _make.resolver_stand(tmp_path, host=host)
    st.start()
    assert [(e.kind, e.fields) for e in st.events.of(OFFER)] == [(OFFER, {"address": OWN})]


def test_no_offer_once_decided(tmp_path):
    host = FakeHost().answer("dns.users_state", _make.users_dns(installed=False, listen=()))
    host.answer("dns.admin_state", _make.admin_dns(installed=False, upstream=None))
    st = _make.resolver_stand(tmp_path, host=host)
    st.api.decision_put("dismissed")
    st.start()
    assert st.events.of(OFFER) == [], "предложение после «не предлагать»"
