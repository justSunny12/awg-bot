"""Резолвер администратора: адрес, постановка, записи сервисов, перехват DNS; правила операций.

Цена ошибки: адрес резолвера администратора совпадает с адресом в подсети пользователей и перехватывает их DNS
(или это публичный адрес, и устройства администратора ходят наружу); постановка без своего резолвера
пользователей ставит экземпляр, которому некому отдавать запросы; отказ записи назван «те же записи»; перехват
ставится там, где обвязки маршрутизации нет.
"""
from __future__ import annotations

import pytest

from awgbot.agent.access.model import ADMINS, CHAT
from awgbot.agent.resolver import api as resolver_api
from awgbot.agent.resolver import model as resolver_model
from awgbot.agent.resolver.model import Record
from awgbot.core.model import Ran
from awgbot.proto.errors import ApiError
from tests5.kit import FakeHost, refused
from tests5.net._rules import Want, problems

from . import _make
from ._make import OWN


def _why(e) -> tuple[str, object]:
    return e.value.name, e.value.data.get("why")


@pytest.mark.parametrize("setting,want", [
    ("10.255.60.60", "10.255.60.60"),                        # частный и вне подсетей пользователей — годится
    ("10.8.1.53", resolver_model.ADMIN_DEFAULT),             # в подсети пользователей — умолчание
    ("203.0.113.53", resolver_model.ADMIN_DEFAULT),          # публичный — умолчание
])
def test_the_admin_address_is_private_and_outside_the_user_subnets_or_the_default(tmp_path, setting, want):
    host = FakeHost().answer("dns.admin_state", _make.admin_dns())
    st = _make.resolver_stand(tmp_path, host=host, settings={"app.client_config.admin_dns": setting},
                              net=_make.FakeDns(want))
    assert st.api.admin().addr == want


@pytest.mark.parametrize("setting,want", [("10.255.60.60", "10.255.60.60"),
                                          ("203.0.113.53", resolver_model.ADMIN_DEFAULT)])
def test_the_address_alone_is_read_without_the_host_and_without_a_probe(tmp_path, setting, want):
    """Тем, кому нужен только адрес (он занят в пространстве адресов туннеля): ни вызова службы хоста, ни пробы
    резолвера — иначе такт, читающий адрес на каждый слот, висел бы на молчащем резолвере."""
    host = FakeHost()                                       # незапрограммированный вызов — провал
    st = _make.resolver_stand(tmp_path, host=host, settings={"app.client_config.admin_dns": setting},
                              net=_make.FakeDns(want))
    assert st.api.admin_addr() == want
    assert st.net.addrs() == [] or want not in st.net.addrs(), "адрес прочитан пробой резолвера"


def test_admin_installed_and_serving(tmp_path):
    host = FakeHost().answer("dns.admin_state", _make.admin_dns())
    st = _make.resolver_stand(tmp_path, host=host, net=_make.FakeDns(resolver_model.ADMIN_DEFAULT))
    got = st.api.admin()
    assert (got.installed, got.serving) == (True, True)
    assert resolver_model.ADMIN_DEFAULT in st.net.addrs(), "«отвечает» — не пробой"


def test_a_refused_admin_state_is_not_known(tmp_path):
    host = FakeHost().refuse("dns.admin_state", "failed", why="read")
    got = _make.resolver_stand(tmp_path, host=host).api.admin()
    assert got.installed is None, "отказ службы хоста стал «не поставлен»"


def test_ensure_without_an_own_users_resolver_is_false_and_runs_nothing(tmp_path):
    host = FakeHost().answer("dns.users_state", _make.users_dns(installed=False, listen=()))
    host.answer("dns.admin_state", _make.admin_dns(installed=False, upstream=None))
    st = _make.resolver_stand(tmp_path, host=host)
    assert st.api.admin_ensure() is False
    assert host.calls_of("dns.admin_ensure") == [], "резолвер администратора поставлен без резолвера пользователей"


def test_ensure_pulls_the_admin_resolver_to_the_users_resolver(tmp_path):
    host = FakeHost().answer("dns.users_state", _make.users_dns())
    host.answer("dns.admin_state", _make.admin_dns())
    host.answer("dns.admin_ensure", Ran(end="ok", how="done"))
    st = _make.resolver_stand(tmp_path, host=host, settings=_make.private())
    assert st.api.admin_ensure() is True
    assert host.calls_of("dns.admin_ensure") == [{"upstream": OWN, "addr": resolver_model.ADMIN_DEFAULT}]


def test_a_refused_ensure_is_failed_script(tmp_path):
    host = FakeHost().answer("dns.users_state", _make.users_dns())
    host.answer("dns.admin_state", _make.admin_dns())
    host.answer("dns.admin_ensure", Ran(end="refused", why="dnsmasq_test", text="DUMMY"))
    st = _make.resolver_stand(tmp_path, host=host, settings=_make.private())
    with pytest.raises(ApiError) as e:
        st.api.admin_ensure()
    assert _why(e) == ("failed", resolver_model.SCRIPT)


REC = [Record(name="nas", host="nas", addr="10.88.0.10", port=445)]


def test_records_reach_the_host_as_they_are(tmp_path):
    host = FakeHost().answer("dns.records_put", True)
    st = _make.resolver_stand(tmp_path, host=host)
    assert st.api.admin_records_put(REC, ["10.88.0.0/24"], "DUMMYdigest") is True
    (call,) = host.calls_of("dns.records_put")
    assert [(s.name, s.addr, s.port) for s in call["services"]] == [("nas", "10.88.0.10", 445)]
    assert (call["nets"], call["digest"]) == (("10.88.0.0/24",), "DUMMYdigest")


def test_the_same_records_are_false(tmp_path):
    host = FakeHost().answer("dns.records_put", False)
    assert _make.resolver_stand(tmp_path, host=host).api.admin_records_put(REC, [], "DUMMYdigest") is False


@pytest.mark.parametrize("code,why,want", [("unavailable", "admin_dns", resolver_model.NOT_INSTALLED),
                                           ("invalid", "shape", resolver_model.RECORD)])
def test_records_refusals_are_the_modules_codes(tmp_path, code, why, want):
    host = FakeHost().refuse("dns.records_put", code, why=why)
    with pytest.raises(ApiError) as e:
        _make.resolver_stand(tmp_path, host=host).api.admin_records_put(REC, [], "DUMMYdigest")
    assert _why(e) == ("failed", want)


def test_intercept_where_routing_is_not_deployed_is_a_quiet_false(tmp_path):
    """Где обвязка маршрутизации не развёрнута, служба хоста таблицу не ставит и говорит об этом отказом
    `not_deployed` — модулю это тихое «перехвата нет», а не отказ."""
    host = FakeHost().refuse("dns.intercept_apply", "unavailable", why="not_deployed")
    st = _make.resolver_stand(tmp_path, host=host)
    assert st.api.intercept_refresh() is False
    assert len(host.calls_of("dns.intercept_apply")) == 1


@pytest.mark.parametrize("code,why", [("unavailable", "scripts"), ("failed", "exit")])
def test_intercept_refused_by_the_host_is_a_refusal_not_a_false(tmp_path, code, why):
    """`False` — только «обвязка не развёрнута». Отказ службы хоста иного рода (генератора обвязки нет, исполнение
    сорвалось) — отказ общей формы: вызывающий, получив `False`, решил бы, что перехвата там и не должно быть,
    и DNS пользователей остался бы без перехвата молча («не узнать ≠ нет»)."""
    host = FakeHost().refuse("dns.intercept_apply", code, why=why)
    st = _make.resolver_stand(tmp_path, host=host)
    e = refused(st.api.intercept_refresh)
    assert (e.name, e.data.get("via"), e.data.get("op"), e.data.get("code"), e.data.get("why")) == \
        ("unavailable", "core", "dns.intercept_apply", code, why), f"отказ службы хоста ушёл не общей формой: {e}"


@pytest.mark.parametrize("ran_why", ["nft_rejected", "locked"])
def test_intercept_the_executor_refused_is_failed_script_not_a_false(tmp_path, ran_why):
    """Исполнитель обвязки отказал (таблица не поставлена; замок обвязки занят чужим прогоном) — отказ
    `failed{why: script}` с причиной исполнителя, а не тихое «перехвата нет»."""
    host = FakeHost().answer("dns.intercept_apply", Ran(end="refused", why=ran_why, text="DUMMY"))
    st = _make.resolver_stand(tmp_path, host=host)
    e = refused(st.api.intercept_refresh)
    assert (e.name, e.data.get("why"), e.data.get("end"), e.data.get("ran_why")) == \
        ("failed", resolver_model.SCRIPT, "refused", ran_why), f"неудача исполнителя названа не по договору: {e}"


def test_intercept_is_put_again_where_routing_is_deployed(tmp_path):
    """Повод поставить таблицу заново — смена адреса резолвера: таблица называет его прямо."""
    host = FakeHost().answer("dns.intercept_apply", Ran(end="ok", how="done"))
    assert _make.resolver_stand(tmp_path, host=host).api.intercept_refresh() is True
    assert len(host.calls_of("dns.intercept_apply")) == 1


def test_the_intercept_address_mirrors_the_delivery_script():
    assert resolver_model.INTERCEPT_ADDR == "10.255.53.1"


# ── правила ──────────────────────────────────────────────────────────────────

WANT = {
    "users": Want("read", ADMINS),
    "offer_due": Want("read", ADMINS),
    "decision_put": Want("act", ADMINS, CHAT),
    "dns_for": Want("read"), "for_moving": Want("read"), "admin": Want("read"), "admin_addr": Want("read"),
    "moving_addr": Want("read"),
    **{op: Want("act") for op in ("moving_start", "moving_promote", "moving_cancel", "admin_ensure",
                                  "admin_records_put", "intercept_refresh")},
}


def test_every_operation_has_the_rule_named_by_the_contract():
    assert problems("resolver", resolver_api.Api, WANT) == []


def test_the_guest_serves_everything_and_the_gateway_nothing():
    assert resolver_api.SERVED == {"server": frozenset(WANT), "gateway": frozenset(), "guest": frozenset(WANT)}


def test_the_address_settings_have_their_checks(tmp_path):
    st = _make.resolver_stand(tmp_path)
    assert {"app.client_config.dns1", "app.client_config.dns2"} <= set(st.built.setting_checks), \
        "проверки адресов DNS не объявлены ядру"
