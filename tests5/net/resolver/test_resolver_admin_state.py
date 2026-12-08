"""Резолвер администратора без пробы (`admin_state`): адрес и поставлен ли.

Цена ошибки: чтение для тех, кому ответ резолвера не нужен, с пробой `UDP :53` длится при молчащем резолвере
дольше потолка чтения; отказ службы хоста, принятый за «не поставлен», снимал бы правило «:53 — только
администратору» по незнанию.
"""
from __future__ import annotations

from awgbot.agent.resolver.model import ADMIN_DEFAULT, AdminState
from tests5.kit import FakeHost

from . import _make


def _host(*, installed: bool | None) -> FakeHost:
    host = FakeHost().answer("dns.users_state", _make.users_dns())
    if installed is None:
        host.refuse("dns.admin_state", "unavailable", why="connect")
    else:
        host.answer("dns.admin_state", _make.admin_dns(installed=installed))
    return host


def test_an_installed_resolver_is_read_without_a_probe(tmp_path):
    st = _make.resolver_stand(tmp_path, host=_host(installed=True), net=_make.FakeDns())
    assert st.api.admin_state() == AdminState(addr=ADMIN_DEFAULT, installed=True)
    assert st.net.asked == [], "проба при чтении без пробы"


def test_a_refused_host_is_unknown_not_absent(tmp_path):
    st = _make.resolver_stand(tmp_path, host=_host(installed=None), net=_make.FakeDns())
    assert st.api.admin_state() == AdminState(addr=ADMIN_DEFAULT, installed=None)
    assert st.net.asked == []
