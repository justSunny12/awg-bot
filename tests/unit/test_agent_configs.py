"""Модуль конфигов агента: конфиг устройства человеку и набору шлюза.

Конфиг собирается заново при каждом запросе: ключи устройства, параметры того
интерфейса, на котором стоит пир, и нынешние настройки установки. Устройствам
профиля администратора (кроме стоящих в слотах шлюзов) — резолвер
администратора, если он поставлен, и сети адресов локальных сетей шлюзов.

Цена ошибки: конфиг двойника с параметрами основного интерфейса — превью
нормальное, а не подключается никто; ссылка устройства в слоте шлюза человеку
— второй вход по чужому пиру; настройка, прочитанная при старте, — экран
показывает одно, а ссылка через минуту несёт другое; резолвер, выданный
лежащим, — устройство администратора без DNS.
"""
from __future__ import annotations

import json
from dataclasses import replace

import pytest

from awgbot.agent.configs import build
from awgbot.agent.configs.model import GATEWAY, LATER, NO_DEVICE, NO_KEY
from awgbot.proto.errors import ApiError
from tests.configsstand import (ADMIN_DEVICE, ADMIN_DNS, ADMIN_GATEWAY, IFACES, KEYLESS_DEVICE, MAIN_IF,
                                MIGRATION_IF, SPACE, SPLIT, TWIN_DEVICE, USER_DEVICE, ConfigsStand)

pytestmark = pytest.mark.unit

NOWHERE = 999


def _why(fn, device):
    with pytest.raises(ApiError) as e:
        fn(device)
    assert e.value.name == "failed"
    return e.value.data["why"]


def _forms(cfg):
    doc = build.decode_vpn(cfg.vpn)
    embedded = json.loads(doc["containers"][0]["awg"]["last_config"])
    return cfg.conf, embedded["config"], doc


def _line(conf: str, key: str) -> str:
    return next(ln.split("=", 1)[1].strip() for ln in conf.splitlines() if ln.startswith(f"{key} ="))


# ── отказы ───────────────────────────────────────────────────────────────────

def test_no_device_is_refused_for_both_forms():
    c = ConfigsStand().configs()
    assert _why(c.of_device, NOWHERE) == NO_DEVICE
    assert _why(c.of_gateway, NOWHERE) == NO_DEVICE


def test_a_gateway_device_is_not_given_to_a_person_but_goes_to_the_gateway_set():
    stand = ConfigsStand()
    c = stand.configs()
    assert _why(c.of_device, ADMIN_GATEWAY) == GATEWAY
    assert ("params", MAIN_IF) not in stand.calls, "отказ — до чтения параметров интерфейса"
    cfg = c.of_gateway(ADMIN_GATEWAY)
    assert cfg.device == ADMIN_GATEWAY and "PrivateKey = DUMMY-PRIV-13" in cfg.conf


@pytest.mark.parametrize("guest, why", [(False, NO_KEY), (True, LATER)])
def test_a_device_without_a_private_key_is_refused_by_where_the_bot_runs(guest, why):
    c = ConfigsStand(guest=guest).configs()
    assert _why(c.of_device, KEYLESS_DEVICE) == why
    assert _why(c.of_gateway, KEYLESS_DEVICE) == why


def test_on_the_guest_instance_a_keyed_device_still_gets_its_config():
    cfg = ConfigsStand(guest=True).configs().of_device(USER_DEVICE)
    assert "PrivateKey = DUMMY-PRIV-10" in cfg.conf


# ── сборка ───────────────────────────────────────────────────────────────────

def test_the_config_is_the_builder_output_byte_for_byte():
    stand = ConfigsStand()
    cfg = stand.configs().of_device(USER_DEVICE)
    s = stand.secrets[USER_DEVICE]
    want = build.generate(stand.site, s.private_key, s.public_key, s.address, IFACES[MAIN_IF], iface=MAIN_IF)
    assert (cfg.device, cfg.conf, cfg.vpn) == (USER_DEVICE, want["conf"], want["vpn"])


def test_the_twin_gets_the_parameters_of_its_own_interface():
    stand = ConfigsStand()
    cfg = stand.configs().of_device(TWIN_DEVICE)
    assert ("params", MIGRATION_IF) in stand.calls and ("params", MAIN_IF) not in stand.calls
    conf, _embedded, doc = _forms(cfg)
    assert _line(conf, "Endpoint").endswith(":51820") and _line(conf, "PublicKey") == "DUMMY-SRV-1"
    assert doc["containers"][0]["awg"]["port"] == "51820"


def test_settings_are_read_at_every_issue():
    stand = ConfigsStand()
    c = stand.configs()
    before = _forms(c.of_device(USER_DEVICE))[2]
    stand.site = replace(stand.site, host="vpn.example.org", dns1="10.8.1.1")
    after = _forms(c.of_device(USER_DEVICE))[2]
    assert before["hostName"] == "203.0.113.10" and after["hostName"] == "vpn.example.org"
    assert after["dns1"] == "10.8.1.1"
    assert [k for k, _ in stand.calls].count("site") == 2


# ── профиль администратора ──────────────────────────────────────────────────

def test_the_admin_device_gets_the_admin_resolver_in_both_dns_fields_of_every_form():
    conf, embedded, doc = _forms(ConfigsStand().configs().of_device(ADMIN_DEVICE))
    assert _line(conf, "DNS") == _line(embedded, "DNS") == f"{ADMIN_DNS}, {ADMIN_DNS}"
    assert doc["dns1"] == doc["dns2"] == ADMIN_DNS


def test_with_a_split_tunnel_the_admin_device_leads_the_space_into_the_tunnel():
    stand = ConfigsStand()
    stand.split()
    conf, embedded, _doc = _forms(stand.configs().of_device(ADMIN_DEVICE))
    assert _line(conf, "AllowedIPs") == _line(embedded, "AllowedIPs") == f"{SPLIT}, {SPACE}"


def test_a_resolver_that_is_down_is_not_given_out():
    stand = ConfigsStand(serving=False)
    stand.split()
    conf = stand.configs().of_device(ADMIN_DEVICE).conf
    assert _line(conf, "DNS") == "1.1.1.1, 1.0.0.1"
    assert _line(conf, "AllowedIPs") == f"{SPLIT}, {SPACE}", "сети пространства от резолвера не зависят"
    assert ("addr", None) not in stand.calls


def test_a_broken_space_gives_the_admin_device_no_extra_nets():
    stand = ConfigsStand(lan=[])
    stand.split()
    assert _line(stand.configs().of_device(ADMIN_DEVICE).conf, "AllowedIPs") == f"{SPLIT}, {ADMIN_DNS}/32"


@pytest.mark.parametrize("device", [USER_DEVICE, ADMIN_GATEWAY])
def test_other_profiles_and_the_admin_gateway_get_what_everyone_gets(device):
    stand = ConfigsStand()
    stand.split()
    c = stand.configs()
    conf = (c.of_gateway if device == ADMIN_GATEWAY else c.of_device)(device).conf
    assert _line(conf, "DNS") == "1.1.1.1, 1.0.0.1" and _line(conf, "AllowedIPs") == SPLIT
    assert not {"serving", "addr", "lan"} & {k for k, _ in stand.calls}


def test_extras_name_the_resolver_and_the_space_only_for_the_admin_profile():
    c = ConfigsStand().configs()
    assert c.extras(1, False) == (ADMIN_DNS, [SPACE])
    assert c.extras(1, True) == ("", [])
    assert c.extras(50, False) == ("", [])


def test_the_resolver_is_asked_whether_it_serves_before_its_address():
    stand = ConfigsStand()
    stand.configs().extras(1, False)
    names = [k for k, _ in stand.calls]
    assert names.index("serving") < names.index("addr")
