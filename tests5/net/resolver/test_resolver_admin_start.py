"""Шаг старта `resolver.admin`: резолвер администратора подтягивается к резолверу пользователей и к поставке на каждом
старте сервера.

Цена ошибки: после обновления с изменённым юнитом или конфигом резолвер администратора остаётся прежним до
ближайшего переезда; шаг ставит резолвер администратора там, где резолвера пользователей нет (запросам некуда
уходить); отказ службы хоста останавливает старт или срывает следующие шаги; шаг идёт раньше дополнения юнита
резолвера или после первого такта записей сервисов.
"""
from __future__ import annotations

import pytest

from awgbot.agent.kernel import starts
from awgbot.agent.kernel.wiring import Built, Start
from awgbot.agent.resolver import model as resolver_model
from awgbot.core.model import Ran
from awgbot.proto.errors import ApiError
from tests5.kit import FakeHost

from . import _make
from ._make import OWN, TWIN

STEP = "resolver.admin"
CUSTOM = "10.255.60.60"                                     # частный, вне подсетей пользователей — годится


def _host(*, users=None) -> FakeHost:
    host = FakeHost().answer("dns.users_state", users or _make.users_dns())
    host.answer("dns.admin_state", _make.admin_dns())
    _make.started(host, "dns.users_dropin")
    _make.job_done(host, "unit")
    return host


def _with_next(st, ran: list[str]) -> list[Built[object]]:
    """Модуль resolver и за ним чужой модуль со своим шагом — виден ли следующий шаг после отказа."""
    def nxt() -> None:
        ran.append("next")
    other: Built[object] = Built("other", object, object(), starts=(Start("other.next", nxt, after_listen=True),))
    return [st.built, other]


def test_the_admin_step_follows_the_dropin_after_the_listener(tmp_path):
    host = _host()
    host.answer("dns.admin_ensure", Ran(end="ok", how="done"))
    st = _make.resolver_stand(tmp_path, host=host, settings=_make.private())
    assert st.start(after_listen=False) == ()
    assert st.start(after_listen=True) == ("resolver.dropin", STEP)
    assert not next(s for s in st.built.starts if s.name == STEP).fatal, "отказ шага останавливал бы процесс"


def test_the_step_pulls_the_admin_resolver_to_the_first_listen_and_the_set_address(tmp_path):
    host = _host(users=_make.users_dns(listen=(OWN, TWIN)))
    host.answer("dns.admin_ensure", Ran(end="ok", how="done"))
    st = _make.resolver_stand(tmp_path, host=host,
                              settings=_make.private(**{"app.client_config.admin_dns": CUSTOM}))
    st.start()
    assert host.calls_of("dns.admin_ensure") == [{"upstream": OWN, "addr": CUSTOM}]


def test_the_step_uses_the_default_address_without_a_setting(tmp_path):
    host = _host()
    host.answer("dns.admin_ensure", Ran(end="ok", how="done"))
    st = _make.resolver_stand(tmp_path, host=host, settings=_make.private())
    st.start()
    assert host.calls_of("dns.admin_ensure") == [{"upstream": OWN, "addr": resolver_model.ADMIN_DEFAULT}]


@pytest.mark.parametrize("users", [_make.users_dns(installed=False, listen=()),
                                   _make.users_dns(installed=True, listen=())],
                         ids=["not_installed", "no_listen"])
def test_no_admin_resolver_without_a_users_resolver_to_forward_to(tmp_path, users):
    host = _host(users=users)                               # dns.admin_ensure не запрограммирован — вызов был бы провалом
    st = _make.resolver_stand(tmp_path, host=host, settings=_make.private())
    assert STEP in st.start()
    assert host.calls_of("dns.admin_ensure") == [], "резолвер администратора поставлен без резолвера пользователей"


@pytest.mark.parametrize("refuse", ["host", "script"])
def test_a_refusal_is_a_failed_step_and_the_start_goes_on(tmp_path, refuse):
    host = _host()
    if refuse == "host":
        host.refuse("dns.admin_ensure", "unavailable", why="connect")
    else:
        host.answer("dns.admin_ensure", Ran(end="refused", why="dnsmasq_test", text="DUMMY"))
    st = _make.resolver_stand(tmp_path, host=host, settings=_make.private())
    ran: list[str] = []
    failed = starts.run(_with_next(st, ran), after_listen=True)
    assert failed == frozenset({STEP})
    assert ran == ["next"], "после отказа резолвера администратора следующий шаг старта не выполнен"
    assert len(host.calls_of("dns.users_dropin")) == 1


def test_a_refused_script_fails_the_step_with_the_script_code(tmp_path, caplog):
    host = _host()
    host.answer("dns.admin_ensure", Ran(end="refused", why="dnsmasq_test", text="DUMMY"))
    st = _make.resolver_stand(tmp_path, host=host, settings=_make.private())
    with caplog.at_level("ERROR", logger="awgbot.kernel.starts"):
        assert starts.run([st.built], after_listen=True) == frozenset({STEP})
    (err,) = [r.exc_info[1] for r in caplog.records if r.exc_info]
    assert isinstance(err, ApiError) and (err.name, err.data.get("why")) == ("failed", resolver_model.SCRIPT), \
        "отказ исполнителя назван не кодом script"


def test_a_refused_dropin_does_not_hold_back_the_admin_step(tmp_path):
    host = FakeHost().answer("dns.users_state", _make.users_dns())
    host.answer("dns.admin_state", _make.admin_dns())
    host.refuse("dns.users_dropin", "unavailable", why="connect")
    host.answer("dns.admin_ensure", Ran(end="ok", how="done"))
    st = _make.resolver_stand(tmp_path, host=host, settings=_make.private())
    assert starts.run([st.built], after_listen=True) == frozenset()
    assert host.calls_of("dns.admin_ensure") == [{"upstream": OWN, "addr": resolver_model.ADMIN_DEFAULT}]
