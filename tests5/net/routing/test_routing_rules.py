"""Правила операций `routing`, перечень того, что исполняет каждая роль, события модуля в каталоге, настройки.

Цена ошибки: выдача доступа через шлюзы, открытая пользователю, — любой включает себе российский трафик через
шлюз администратора; личный список, закрытый держателю, — друг не правит список своего устройства; чтение
доступа одного профиля открыто чужому — видно, кому что разрешено; развёртывание обвязки с терминала мимо
правила чата; шлюз собирает модуль, которого у него нет, и регистрирует на проводе чужие операции.
"""
from __future__ import annotations

import tomllib
from typing import get_args

from awgbot.agent.access.model import ADAPTERS, ADMINS, CHAT, HANDS
from awgbot.agent.routing import api as routing_api
from awgbot.agent.routing import model as routing_model
from tests5.kit.events import CATALOG_PATH, shipped
from tests5.net._rules import Want, problems

ADMIN_READ = Want("read", ADMINS)
ADMIN_ACT = Want("act", ADMINS, CHAT)
OWN_READ = Want("read", HANDS, owning="self", arg="profile")
OWN_ACT = Want("act", HANDS, CHAT, owning="self", arg="profile")

WANT = {
    # доступ целиком бот читает и от своего имени: по нему он решает, быть ли в панели шлюзам
    "engine": Want("read", ADMINS | ADAPTERS), "active": ADMIN_READ, "slot": ADMIN_READ, "slots": ADMIN_READ, "monitor": ADMIN_READ,
    "grants": ADMIN_READ, "lists": ADMIN_READ, "doctor": ADMIN_READ,
    "provision": ADMIN_ACT, "enabled_put": ADMIN_ACT, "probe": ADMIN_ACT, "switch": ADMIN_ACT,
    "grants_put": ADMIN_ACT, "lists_refresh": ADMIN_ACT,
    "release": Want("act"), "slot_policy_put": Want("act"), "table": Want("read"), "subjects": Want("read"),
    "grant": OWN_READ, "subject": OWN_READ, "domains": OWN_READ,
    "device": Want("read", HANDS, owning="device", arg="device"),
    "subject_put": OWN_ACT, "domains_add": OWN_ACT, "domain_remove": OWN_ACT, "domains_clear": OWN_ACT,
}


def test_every_operation_has_the_rule_named_by_the_contract():
    assert problems("routing", routing_api.Api, WANT) == []


def test_there_are_twenty_six_operations():
    assert len(WANT) == 26 and set(routing_api.SERVED["server"]) == set(WANT)


def test_the_server_serves_everything_and_the_gateway_nothing():
    every = frozenset(WANT)
    assert routing_api.SERVED == {"server": every, "gateway": frozenset()}


def test_the_module_owns_exactly_its_events():
    cat = shipped()
    own = sorted(n for n in cat.names() if cat.owner(n) == "agent.routing")
    assert own == sorted([
        "evt_regionalRouting_access_granted", "evt_regionalRouting_access_revoked",
        "evt_regionalRouting_apply_failed", "evt_regionalRouting_apply_restored",
        "evt_regionalRouting_gateway_switched", "evt_regionalRouting_lists_source_restored",
        "evt_regionalRouting_lists_update_failed", "evt_regionalRouting_provision",
            "evt_regionalRouting_restored",
        "evt_regionalRouting_standby_down", "evt_regionalRouting_standby_up",
        "evt_regionalRouting_system_dnsmasq_disabled", "evt_regionalRouting_unavailable"])


def test_the_line_word_is_a_reason_of_the_switch_and_a_variant_of_unavailable():
    """Шлюз другой линии выпуска: перекладка трафика называет причину `line`, а нет живого своего — `unavailable · line`."""
    assert "line" in get_args(routing_model.SwitchWhy)
    cat = shipped()
    assert cat.variants("evt_regionalRouting_unavailable") == ("switch_refused", "no_path", "gateway_down", "line")
    assert cat.variants("evt_regionalRouting_lists_update_failed") == ("down", "gone", "empty")


def test_the_apply_events_are_said_once_by_one_logical_name():
    raw = tomllib.loads(CATALOG_PATH.read_text(encoding="utf-8"))
    assert raw["evt_regionalRouting_apply_failed"]["once"] == "routing.apply_told"
    assert raw["evt_regionalRouting_apply_restored"]["once"] == "routing.apply_told"


def test_sixteen_settings_and_none_of_them_is_the_link_of_the_slots():
    keys = [s.key for s in routing_model.SETTINGS]
    assert len(keys) == 16 and len(set(keys)) == 16
    assert "app.routing.client_subnet" not in keys, "подсеть пользователей — у peers, а не настройкой маршрутизации"
    assert "app.routing.gw_interface" not in keys, "линк обвязки — настройка слотов, а не маршрутизации"


def test_the_outward_limits_keep_ten_seconds():
    """Таймауты наружу ≤ 10 с: две попытки зонда укладываются в 10 с, запрос к источнику — не дольше 10 с."""
    assert 2 * routing_model.PROBE_TRY_S <= 10
    assert routing_model.LISTS_FETCH_S <= 10
    assert routing_model.UP_STREAK == 3
