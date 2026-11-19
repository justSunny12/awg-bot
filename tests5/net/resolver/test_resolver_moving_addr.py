"""Адрес резолвера двойников окна переезда (`moving_addr`) — резерву: DNS гостевой зоны второго сервера; подпись —
та, что ждёт узкий протокол пакета.

Цена ошибки: гость второго сервера получает зону без резолвера двойников — у двойников переезда на резерве нет DNS;
пустая настройка отдаётся пустой строкой вместо «не назначен» — в зону уходит негодный адрес; чтение ходит к
службе хоста посреди сборки пакета; после отмены переезда прежний адрес продолжает ехать в пакет.
"""
from __future__ import annotations

from awgbot.agent.reserve.package import ports as package_ports
from awgbot.agent.resolver import api as resolver_api
from awgbot.proto.ops import same_signature
from tests5.kit import FakeHost

from . import _make
from ._make import MOVING, TWIN


def test_the_operation_has_the_name_and_signature_of_the_package_protocol():
    got = getattr(resolver_api.Api, "moving_addr", None)
    assert got is not None, "у resolver нет операции moving_addr — пакет не соберётся без переходника"
    same_signature("resolver.moving_addr", package_ports.Resolver.moving_addr, got)


def test_without_an_address_for_twins_it_is_none(tmp_path):
    assert _make.resolver_stand(tmp_path).api.moving_addr() is None, "«не назначен» отдан не отдельным значением"


def test_the_address_is_the_setting(tmp_path):
    st = _make.resolver_stand(tmp_path, moving=True, settings={"app.awg.migration_dns": TWIN})
    assert st.api.moving_addr() == TWIN


def test_the_read_does_not_ask_the_host(tmp_path):
    st = _make.resolver_stand(tmp_path, moving=True, settings={"app.awg.migration_dns": TWIN})
    before = list(st.fakehost.ops())
    st.api.moving_addr()
    assert st.fakehost.ops() == before, "адрес двойников спрашивал службу хоста"


def test_it_follows_the_window_from_start_to_cancel(tmp_path):
    host = FakeHost().answer("dns.users_state", _make.users_dns())
    _make.started(host, "dns.users_listen_add", "dns.users_listen_drop")
    _make.job_done(host, "added")
    st = _make.resolver_stand(tmp_path, host=host, moving=True, settings=_make.private())
    assert st.api.moving_addr() is None
    st.api.moving_start(MOVING)
    assert st.api.moving_addr() == TWIN, "адрес, записанный началом окна, не виден чтению"
    st.api.moving_cancel()
    assert st.api.moving_addr() is None, "после отмены окна адрес двойников всё ещё отдаётся"


def test_the_guest_reads_it_too(tmp_path):
    st = _make.resolver_stand(tmp_path, role="guest", settings={"app.awg.migration_dns": TWIN})
    assert st.api.moving_addr() == TWIN
