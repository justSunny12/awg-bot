"""Резолвер администратора: первая постановка будит сверку файервола; негодный адрес — одна строка журнала.

Цена ошибки: после первой постановки правило «:53 резолвера администратора — только его устройствам» встаёт лишь
ближайшим тактом сверки — до него записи сервисов локальных сетей отвечают любому устройству туннеля; запись при
каждой постановке будила бы сверку на каждом старте; при «не узнать» побудка пропускалась бы, хотя резолвер мог
встать впервые; негодная настройка
адреса даёт строку журнала на каждую сборку таблицы и каждый такт без конца.
"""
from __future__ import annotations

import logging

from awgbot.agent.resolver.model import ADMIN_DEFAULT, ADMIN_DNS
from awgbot.core.model import Ran
from tests5.kit import FakeHost

from . import _make

STEP = "resolver.admin"
LOGGER = "awgbot.agent.resolver"


def _host(*, installed: bool | None) -> FakeHost:
    host = FakeHost().answer("dns.users_state", _make.users_dns())
    if installed is None:
        host.refuse("dns.admin_state", "unavailable", why="connect")
    else:
        host.answer("dns.admin_state", _make.admin_dns(installed=installed))
    host.answer("dns.admin_ensure", Ran(end="ok", how="done"))
    return host


def _owners_after_step(tmp_path, host: FakeHost) -> list[frozenset[str]]:
    st = _make.resolver_stand(tmp_path, host=host, settings=_make.private())
    seen: list[frozenset[str]] = []
    st.kernel.on_commit(lambda c: seen.append(frozenset(c.owners)))
    next(s for s in st.built.starts if s.name == STEP).run()
    assert host.calls_of("dns.admin_ensure"), "резолвер администратора не подтянут"
    return seen


def test_the_first_install_commits_a_write_of_the_module(tmp_path):
    seen = _owners_after_step(tmp_path, _host(installed=False))
    assert any("resolver" in o for o in seen), seen


def test_an_installed_resolver_commits_nothing(tmp_path):
    assert _owners_after_step(tmp_path, _host(installed=True)) == []


def test_an_unknown_state_wakes_the_sync_too(tmp_path):
    seen = _owners_after_step(tmp_path, _host(installed=None))
    assert any("resolver" in o for o in seen), "прежнее состояние не узнать — побудка пропущена"


def _warnings(caplog) -> int:
    return sum(1 for r in caplog.records if r.name == LOGGER and r.levelno == logging.WARNING)


def test_a_bad_admin_address_is_logged_once_per_value(tmp_path, caplog):
    st = _make.resolver_stand(tmp_path, settings={ADMIN_DNS.key: "not-an-address"})
    with caplog.at_level(logging.WARNING, logger=LOGGER):
        for _ in range(3):
            assert str(st.api.admin_addr()) == ADMIN_DEFAULT
        assert _warnings(caplog) == 1
        st.conf.put(ADMIN_DNS, "192.0.2.53")                 # публичный — другое негодное значение
        for _ in range(3):
            assert str(st.api.admin_addr()) == ADMIN_DEFAULT
        assert _warnings(caplog) == 2
        st.conf.put(ADMIN_DNS, "10.255.60.60")
        assert str(st.api.admin_addr()) == "10.255.60.60"
        st.conf.put(ADMIN_DNS, "not-an-address")             # то же негодное после годного — снова строка
        st.api.admin_addr()
        assert _warnings(caplog) == 3
