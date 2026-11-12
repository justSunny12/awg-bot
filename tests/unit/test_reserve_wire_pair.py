"""Пара, сессия и РФ-доступ через второй сервер — модулями агента: то, на что
опираются соседи и что сборка прежнего пути должна сохранить сверх общего
(`test_reserve_wire.py`).

Цена ошибки: свойство-окно в память стало методом — чужой файл получает
связанный метод вместо словаря, взгляды шлюзов и живость линка пары молча
пропадают; вызов `reserve_new_generation` через `self` пошёл мимо объекта —
гостевой экземпляр меняет ключи хоста в обход отказа; второй замок пары —
две дорожки пишут `rsv_*` вперемешку; имя линка пары или набор Telegram,
взятые не тем путём, — пустой слот «шлюзы второго» и линк шлюза без выхода
в Telegram; имя журнала сменилось — строки state и compat уходят под чужим
именем.
"""
from __future__ import annotations

import inspect
import logging

import pytest

from awgbot.domain.services import Services
from awgbot.domain.services.reserve import guest, state as legacy_state
from awgbot.agent.reserve.pair import compat, pairing, state
from awgbot.agent.reserve.rfpeer import offer, slot
from awgbot.agent.reserve.session import gwguest, gwside, liveness, session

pytestmark = pytest.mark.unit


# ── свойства-окна в память ───────────────────────────────────────────────────

@pytest.mark.parametrize("name,module", [("_lv", liveness), ("_gwv", gwguest)])
def test_the_window_into_memory_stays_a_property_of_the_services(name, module):
    attr = inspect.getattr_static(Services, name)
    assert isinstance(attr, property) and attr.fget is getattr(module, name)


def test_the_gateway_views_window_is_read_by_a_function_of_another_file(services):
    views = services._gwv
    assert views is services._gwv is services.__dict__["_rsv_gwviews"], "окно отдаёт одну память экземпляра"
    views[5] = {"online": True}
    views[6] = {"online": False}
    assert services._quorum_gw_channel_alive(5) is True
    assert services._quorum_gw_channel_alive(6) is False


def test_the_pair_liveness_window_keeps_one_machine_per_instance(services):
    lv = services._lv
    assert lv is services._lv is services.__dict__["_reserve_liveness"]


# ── отказ гостю на вызове своего имени ───────────────────────────────────────

def _keys(services) -> None:
    services.reserve_paired = lambda: True
    services.rsv_put("rsv_keys", {"m": "00" * 32, "m_gen": 1, "k": "00" * 32, "k_gen": 1})


def test_a_new_generation_called_through_self_is_refused_on_the_guest(services, caplog):
    _keys(services)
    assert services.guest_install_refusals() == []
    with caplog.at_level(logging.WARNING, logger="awgbot.services"):
        services._reserve_after_gateway_change("DUMMY")
    assert services.rsv_get("rsv_keys")["m_gen"] == 1, "гость сменил поколение ключей хоста"
    assert any(guest.GUEST_REFUSED in r.getMessage() for r in caplog.records)


def test_a_new_generation_called_through_self_runs_outside_the_guest(services):
    _keys(services)
    services._reserve_after_gateway_change("DUMMY")
    assert services.rsv_get("rsv_keys")["m_gen"] == 2


# ── общий замок и значения соседей ───────────────────────────────────────────

def test_the_pair_lock_is_one_object_for_every_part():
    from awgbot.agent.reserve.journal import follow, ship
    from awgbot.agent.reserve.pair import invite, keys, unpair
    users = (legacy_state, follow, ship, invite, keys, unpair, pairing, session, gwside, offer)
    assert all(m._LOCK is state._LOCK for m in users)


def test_the_pair_link_name_comes_from_the_host_module():
    from awgbot.domain.services.reserve import rfpeer as legacy_rfpeer
    from awgbot.infra.routing import rfpeer as host
    assert slot.RF_PEER_IF is host.PAIR_IF and legacy_rfpeer.RF_PEER_IF is host.PAIR_IF


def test_the_telegram_set_of_the_gateway_link_is_the_firewall_one():
    from awgbot.infra.nftguard import common
    assert gwside.TG_OUT4 is common.TG_OUT4 and list(gwside.TG_OUT4)


def test_the_obfuscation_names_of_the_pair_secrets_are_the_config_ones():
    from awgbot.util import wgkeys
    assert pairing._OBF_ENV == tuple(k.upper() for k in wgkeys.OBF_KEYS)


@pytest.mark.parametrize("module,name", [(state, "state"), (compat, "compat")])
def test_the_log_name_is_the_previous_one(module, name):
    assert module.log.name == f"awgbot.domain.services.reserve.{name}"
