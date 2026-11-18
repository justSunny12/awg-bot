"""Конфиг устройства (`of_device`, `of_gateway`): текст и ссылка `vpn://`, параметры интерфейса пира, DNS,
резолвер администратора и пространство локальных сетей, отказы; секреты не уходят в отказы.

Цена ошибки: устройство получает конфиг с чужим ключом сервера, портом или обфускацией (двойник переезда — со
старого интерфейса) и не подключается; на линуксе `.conf` с пустым `I2 =` не поднимает интерфейс; устройству
администратора резолвер, который лежит, ломает DNS; пользователь получает пространство адресов шлюзов;
человеку выдаётся конфиг устройства шлюза; закрытый ключ попадает в отказ и оттуда — в журнал или чат.
"""
from __future__ import annotations

import json

import pytest

from awgbot.agent.configs import model as configs_model
from awgbot.agent.resolver.model import Admin, Dns
from awgbot.proto.errors import ApiError

from . import _make
from ._make import ADMIN_DNS, HOST, MOVING, MOVING_PUB, PSK, SERVER_PUB


def _why(e) -> tuple[str, object]:
    return e.value.name, e.value.data.get("why")


def _issue(tmp_path, s=None, **kw):
    ports = _make.Ports().device(s or _make.secret())
    st, ports = _make.configs_stand(tmp_path, ports=ports, **kw)
    return st, ports


# ── норма ────────────────────────────────────────────────────────────────────

def test_the_config_carries_the_device_keys_and_the_interface_of_its_peer(tmp_path):
    s = _make.secret()
    st, _ = _issue(tmp_path, s)
    got = st.api.of_device(5)
    assert got.device == 5
    c = got.conf
    assert "[Interface]" in c and "[Peer]" in c
    assert _make.lines(c, "PrivateKey") == [s.private_key]
    assert _make.lines(c, "Address")[0].startswith("10.8.1.5"), "адрес устройства не тот"
    assert _make.lines(c, "DNS") == ["1.1.1.1, 1.0.0.1"]
    assert _make.lines(c, "PublicKey") == [SERVER_PUB] and _make.lines(c, "PresharedKey") == [PSK]
    assert _make.lines(c, "Endpoint") == [f"{HOST}:51820"], "адрес или порт сервера не те"
    assert _make.lines(c, "Jc") == ["4"] and _make.lines(c, "I1") == ["<r 2>"]


def test_an_empty_second_dns_is_one_address_in_the_file_and_an_empty_field_in_the_link(tmp_path):
    """Второй адрес DNS пуст — в отдельном файле строка `DNS` несёт один адрес, без висящей запятой; поле `dns2`
    ссылки и строка встроенного конфига остаются с пустым вторым полем, как их собирает приложение."""
    ports = _make.Ports().device(_make.secret())
    ports.resolver.reset("dns_for").answer_with("dns_for", lambda iface: Dns(dns1="1.1.1.1", dns2=None))
    st, _ = _make.configs_stand(tmp_path, ports=ports)
    got = st.api.of_device(5)
    assert [ln for ln in got.conf.splitlines() if ln.startswith("DNS")] == ["DNS = 1.1.1.1"]
    doc, _, inner = _make.embedded(got.vpn)
    assert (doc["dns1"], doc["dns2"]) == ("1.1.1.1", ""), "ссылка назвала пустой второй адрес иначе"
    assert [ln for ln in inner.splitlines() if ln.startswith("DNS")] == ["DNS = 1.1.1.1, "]


def test_the_link_carries_the_same_device_for_the_application(tmp_path):
    s = _make.secret()
    st, _ = _issue(tmp_path, s)
    got = st.api.of_device(5)
    doc, last, inner = _make.embedded(got.vpn)
    assert doc["containers"][0]["container"] == "amnezia-awg2", "идентификатор протокола не установки"
    assert (last["client_priv_key"], last["client_ip"]) == (s.private_key, "10.8.1.5")
    assert doc["containers"][0]["awg"]["subnet_address"] == "10.8.1.0", "ссылка называет не подсеть устройства"
    assert _make.lines(inner, "PrivateKey") == [s.private_key]


def test_empty_protocol_options_are_omitted_in_the_file_and_kept_in_the_link(tmp_path):
    st, _ = _issue(tmp_path)
    got = st.api.of_device(5)
    assert _make.lines(got.conf, "I2") == [], "пустое `I2 =` в `.conf`: на линуксе интерфейс не поднимется"
    _, _, inner = _make.embedded(got.vpn)
    assert _make.lines(inner, "I2") == [""], "встроенный конфиг потерял пустое поле эталона"


def test_options_follow_the_fixed_order(tmp_path):
    st, _ = _issue(tmp_path)
    keys = [ln.split("=", 1)[0].strip() for ln in st.api.of_device(5).conf.splitlines() if "=" in ln]
    seen = [k for k in keys if k in configs_model.OBF_ORDER]
    assert seen == sorted(seen, key=configs_model.OBF_ORDER.index), "параметры протокола не в порядке эталона"


def test_the_twin_gets_its_own_interface_port_key_dns_and_protocol(tmp_path):
    ports = _make.Ports().device(_make.secret(address="10.8.2.5", iface=MOVING))
    ports.generation.reset("protocol_id").answer("protocol_id", "amnezia-awg3")
    ports.resolver.reset("dns_for").answer_with("dns_for", lambda iface: Dns(dns1="10.8.2.1", dns2="10.8.2.1"))
    st, ports = _make.configs_stand(tmp_path, ports=ports)
    got = st.api.of_device(5)
    assert _make.lines(got.conf, "Endpoint") == [f"{HOST}:51821"] and _make.lines(got.conf, "PublicKey") == [MOVING_PUB]
    assert _make.lines(got.conf, "DNS") == ["10.8.2.1, 10.8.2.1"]
    assert [c["iface"] for c in ports.peers.calls_of("params")] == [MOVING], "параметры не интерфейса пира"
    doc, _, _ = _make.embedded(got.vpn)
    assert doc["containers"][0]["container"] == "amnezia-awg3", "двойник получил протокол установки"
    assert doc["containers"][0]["awg"]["subnet_address"] == "10.8.2.0"


def test_the_server_address_is_read_at_every_issue(tmp_path):
    st, _ = _issue(tmp_path)
    st.api.of_device(5)
    st.conf.change("app.network.server_host", "vpn.example.org")
    assert _make.lines(st.api.of_device(5).conf, "Endpoint") == ["vpn.example.org:51820"], \
        "смена адреса сервера не видна до перезапуска"


# ── резолвер администратора и пространство ───────────────────────────────────

SPLIT = {"app.client_config.allowed_ips": "10.8.1.0/24, 192.168.1.0/24"}


def test_the_admin_device_gets_the_admin_resolver_in_both_fields_of_both_forms(tmp_path):
    st, _ = _issue(tmp_path, admin_profile=2)
    got = st.api.of_device(5)
    assert _make.lines(got.conf, "DNS") == [f"{ADMIN_DNS}, {ADMIN_DNS}"]
    _, _, inner = _make.embedded(got.vpn)
    assert _make.lines(inner, "DNS") == [f"{ADMIN_DNS}, {ADMIN_DNS}"], "ссылка несёт прежний DNS"


def test_with_a_split_tunnel_the_admin_device_gets_the_space_and_the_resolver_32(tmp_path):
    st, _ = _issue(tmp_path, admin_profile=2, settings=SPLIT)
    allowed = _make.lines(st.api.of_device(5).conf, "AllowedIPs")[0]
    assert "10.88.0.0/16" in allowed, "пространство локальных сетей не в туннеле"
    assert f"{ADMIN_DNS}/32" in allowed, "резолвер администратора не в туннеле"


def test_a_covering_line_is_given_as_it_is(tmp_path):
    st, _ = _issue(tmp_path, admin_profile=2)
    assert _make.lines(st.api.of_device(5).conf, "AllowedIPs") == ["0.0.0.0/0, ::/0"], \
        "база покрывает всё, а к ней дописаны сети"


@pytest.mark.parametrize("admin", [Admin(addr=ADMIN_DNS, installed=True, serving=False),
                                   Admin(addr=ADMIN_DNS, installed=False, serving=None),
                                   Admin(addr=ADMIN_DNS, installed=None, serving=None)])
def test_a_resolver_that_is_down_or_unknown_is_not_given(tmp_path, admin):
    ports = _make.Ports().device(_make.secret())
    ports.resolver.reset("admin").answer("admin", admin)
    st, _ = _make.configs_stand(tmp_path, ports=ports, admin_profile=2, settings=SPLIT)
    c = st.api.of_device(5).conf
    assert _make.lines(c, "DNS") == ["1.1.1.1, 1.0.0.1"], "лежащий резолвер администратора выдан"
    assert ADMIN_DNS not in _make.lines(c, "AllowedIPs")[0]


def test_other_profiles_get_what_everyone_gets(tmp_path):
    st, ports = _issue(tmp_path, admin_profile=99, settings=SPLIT)
    c = st.api.of_device(5).conf
    assert _make.lines(c, "DNS") == ["1.1.1.1, 1.0.0.1"]
    assert _make.lines(c, "AllowedIPs") == ["10.8.1.0/24, 192.168.1.0/24"], "пользователю выдано пространство шлюзов"


def test_an_empty_space_gives_the_admin_device_no_extra_nets(tmp_path):
    ports = _make.Ports().device(_make.secret())
    ports.lan.reset("nets").answer("nets", [])
    st, _ = _make.configs_stand(tmp_path, ports=ports, admin_profile=2, settings=SPLIT)
    allowed = _make.lines(st.api.of_device(5).conf, "AllowedIPs")[0]
    assert "10.88.0.0/16" not in allowed


def test_the_admin_gateway_device_gets_what_everyone_gets(tmp_path):
    ports = _make.Ports().device(_make.secret(gateway=True))
    st, _ = _make.configs_stand(tmp_path, ports=ports, admin_profile=2, settings=SPLIT)
    got = st.api.of_gateway(5)
    c = got.conf
    # конфиг слота — в форме аплинка шлюза (докстрока `build.py`): без строки DNS и с `Table = off`
    assert _make.lines(c, "DNS") == [] and _make.lines(c, "Table") == ["off"], "конфиг слота не в форме аплинка"
    _, _, inner = _make.embedded(got.vpn)
    assert _make.lines(inner, "DNS") == ["1.1.1.1, 1.0.0.1"], "устройству шлюза — резолвер администратора"
    assert _make.lines(c, "AllowedIPs") == ["10.8.1.0/24, 192.168.1.0/24"]


# ── отказы ───────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("op", ["of_device", "of_gateway"])
def test_no_device_is_refused(tmp_path, op):
    ports = _make.Ports()
    ports.devices.refuse("secret", "failed", {"why": "no_device"})
    st, _ = _make.configs_stand(tmp_path, ports=ports)
    with pytest.raises(ApiError) as e:
        getattr(st.api, op)(5)
    assert _why(e) == ("failed", configs_model.NO_DEVICE)


def test_a_gateway_device_is_not_given_to_a_person_but_goes_to_the_gateway(tmp_path):
    st, _ = _issue(tmp_path, _make.secret(gateway=True))
    with pytest.raises(ApiError) as e:
        st.api.of_device(5)
    assert _why(e) == ("failed", configs_model.GATEWAY)
    assert st.api.of_gateway(5).device == 5


def test_a_device_without_a_private_key_is_no_key(tmp_path):
    st, _ = _issue(tmp_path, _make.secret(keyed=False))
    with pytest.raises(ApiError) as e:
        st.api.of_device(5)
    assert _why(e) == ("failed", configs_model.NO_KEY)


def test_on_the_guest_a_device_without_a_key_is_later(tmp_path):
    st, _ = _issue(tmp_path, _make.secret(keyed=False), role="guest")
    with pytest.raises(ApiError) as e:
        st.api.of_device(5)
    assert _why(e) == ("failed", configs_model.LATER)


def test_on_the_guest_a_keyed_device_still_gets_its_config(tmp_path):
    st, _ = _issue(tmp_path, role="guest")
    assert st.api.of_device(5).device == 5


def test_a_refusal_after_the_keys_were_read_carries_no_secret(tmp_path):
    s = _make.secret()
    ports = _make.Ports().device(s)
    ports.peers.reset("params").refuse("params", "unavailable", {"via": "core", "op": "iface.params",
                                                                "code": "failed", "why": "read", "detail": ""})
    st, _ = _make.configs_stand(tmp_path, ports=ports)
    with pytest.raises(ApiError) as e:
        st.api.of_device(5)
    text = json.dumps(e.value.data, ensure_ascii=False, default=str) + str(e.value)
    for secret_value in (s.private_key, s.preshared_key):
        assert secret_value not in text, "секрет устройства попал в отказ"
    assert st.events.kinds() == [], "у configs событий нет, а выпущено"
