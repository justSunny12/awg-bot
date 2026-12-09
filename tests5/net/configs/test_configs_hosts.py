"""Адреса сервера и параметры конфигов: `server_host`, `own_host`, `server_name`, `keepalive`, `protocol_put`;
пробуждение верхних правкой настройки; правила операций.

Цена ошибки: линк шлюза и пара получают адрес для пользователей вместо своего непереключаемого (и рвутся при
переключении записи DNS) или мусор из настройки вместо адреса; слоты не узнают о смене адреса сервера до
перезапуска; финал переезда не меняет протокол — новые устройства рождаются прежнего поколения; конфиг
устройства или его чтение для слотов открыты не тем.
"""
from __future__ import annotations

import pytest

from awgbot.agent.access.model import HANDS
from awgbot.agent.configs import api as configs_api
from awgbot.agent.configs import model as configs_model
from awgbot.proto.errors import ApiError
from tests5.net._rules import Want, problems

from . import _make


def _st(tmp_path, **settings):
    st, _ = _make.configs_stand(tmp_path, settings=settings)
    return st


def test_server_host_is_the_setting_and_empty_is_not_set(tmp_path):
    assert _st(tmp_path / "a").api.server_host() == _make.HOST
    assert _st(tmp_path / "b", **{"app.network.server_host": ""}).api.server_host() == ""


@pytest.mark.parametrize("self_host,want", [
    ("198.51.100.7", "198.51.100.7"),                    # задан и похож на адрес
    ("own.example.org", "own.example.org"),
    ("", _make.HOST),                                    # не задан — адрес для пользователей
])
def test_own_host_is_the_self_host_when_set_and_like_an_address(tmp_path, self_host, want):
    assert _st(tmp_path, **{"app.network.self_host": self_host}).api.own_host() == want


def test_own_host_ignores_a_self_host_that_is_not_like_an_address(tmp_path):
    st = _st(tmp_path)
    st.conf.change("app.network.self_host", "not an address!")      # правка файла мимо проверок
    assert st.api.own_host() == _make.HOST, "мусор настройки ушёл линкам вместо адреса"


def test_own_host_with_nothing_set_is_empty(tmp_path):
    assert _st(tmp_path, **{"app.network.server_host": ""}).api.own_host() == ""


def test_server_name_and_keepalive_are_the_settings_as_written(tmp_path):
    st = _st(tmp_path, **{"app.client_config.server_name": "Север", "app.client_config.keepalive_seconds": "25-35"})
    assert (st.api.server_name(), st.api.keepalive()) == ("Север", "25-35")
    st.conf.change("app.client_config.keepalive_seconds", "25")
    assert st.api.keepalive() == "25", "keepalive читается не как записан сейчас"


def test_protocol_put_writes_the_setting_and_says_whether_it_changed(tmp_path):
    st = _st(tmp_path)
    assert st.api.protocol_put("amnezia-awg3") is True
    assert st.conf.get(configs_model.PROTOCOL_ID) == "amnezia-awg3"
    assert st.api.protocol_put("amnezia-awg3") is False, "та же запись названа сменой"


def test_the_address_and_name_settings_have_their_checks(tmp_path):
    st = _st(tmp_path)
    assert {"app.network.server_host", "app.client_config.server_name"} <= set(st.built.setting_checks)


def test_configs_has_no_ticks_no_host_side_and_no_events(tmp_path):
    st = _st(tmp_path)
    assert st.built.jobs == () and st.built.tasks == (), "у configs появились такты"
    assert st.built.acks == {} and st.built.once == frozenset()


# ── правила ──────────────────────────────────────────────────────────────────

WANT = {
    "of_device": Want("read", HANDS, owning="device", arg="device", secret=True),
    "of_gateway": Want("read", secret=True),
    "server_host": Want("read"), "own_host": Want("read"), "server_name": Want("read"), "keepalive": Want("read"),
    "protocol_put": Want("act"),
}


def test_every_operation_has_the_rule_named_by_the_contract():
    assert problems("configs", configs_api.Api, WANT) == []


def test_the_server_serves_every_operation_and_the_gateway_none():
    assert configs_api.SERVED == {
        "server": frozenset(WANT), "gateway": frozenset(),
    }


@pytest.mark.parametrize("word", ["2001:db8::1", "::1", "fe80::1%eth0", "::ffff:192.0.2.1"])
def test_the_address_setting_refuses_ipv6(tmp_path, word):
    check = _st(tmp_path).built.setting_checks["app.network.server_host"]
    with pytest.raises(ApiError) as e:
        check(word)
    assert (e.value.name, e.value.data.get("why")) == ("invalid", "host")


@pytest.mark.parametrize("word", ["203.0.113.7", "vpn.example.org"])
def test_the_address_setting_takes_ipv4_and_a_name(tmp_path, word):
    assert _st(tmp_path).built.setting_checks["app.network.server_host"](word) == word
