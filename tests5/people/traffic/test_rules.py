"""Договор traffic без исполнения: правила операций, состав, роли сборки, порты, события, настройки.

Цена ошибки: пользователь читает расход чужого профиля или ставит предел устройству, которое ему только
передано; администратор правит пределы с терминала мимо чата; опрос, сброс месяца и слияние открываются
с провода — счётчики обнуляются чужой командой; профиль администратора закрывается пределом; модуль трафика
попадает в сборку шлюза; событие трафика выпускает не тот модуль — очередь отвергает его в работе.
"""
from __future__ import annotations

import inspect

import pytest

from awgbot.agent.access.model import ADMINS, CHAT, HANDS, USERS, Rule, table
from awgbot.agent.traffic import api as traffic_api
from awgbot.agent.traffic import model as traffic_model
from awgbot.proto.codec import MethodCodec
from awgbot.proto.errors import ApiError
from awgbot.proto.ops import kind_of, ops_of
from tests5.kit.events import shipped


@pytest.fixture(scope="module")
def rules() -> dict[str, Rule]:
    return {k.split(".", 1)[1]: v for k, v in table({"traffic": traffic_api.Api}).items()}


OPS = {"month", "of_device", "of_devices", "of_held", "of_gateways", "month_total", "months", "online", "handshakes",
       "live", "rf_by_profile", "rf_shown", "bonus", "bonus_parse", "limit_device_put", "limit_profile_put",
       "period_reset", "merge", "poll", "limits_tick", "month_reset", "recheck", "deltas_apply", "month_replay",
       "period_replay", "rf_transit"}
READS = {"month", "of_device", "of_devices", "of_held", "of_gateways", "month_total", "months", "online", "handshakes",
         "live", "rf_by_profile", "rf_shown", "bonus", "bonus_parse", "rf_transit"}


def test_the_contract_has_exactly_the_twenty_six_operations():
    ops = ops_of(traffic_api.Api, "traffic")
    assert set(ops) == OPS
    assert {n for n in ops if kind_of(ops[n]) == "read"} == READS


def test_traffic_serves_the_server_and_the_guest_but_not_the_gateway():
    assert set(traffic_api.SERVED["server"]) == set(traffic_api.SERVED["guest"]) == OPS
    assert traffic_api.SERVED["gateway"] == frozenset(), "трафик попал в сборку шлюза"


def test_the_month_of_a_profile_is_for_its_owner_or_its_holder_profile(rules):
    assert rules["month"] == Rule(roles=HANDS, owning="self", arg="profile")


def test_a_device_usage_is_open_to_whoever_holds_the_device(rules):
    """Держатель видит расход переданного устройства и предел профиля-владельца на нём."""
    assert rules["of_device"] == Rule(roles=HANDS, owning="device", arg="device")


@pytest.mark.parametrize("op, arg", [("of_devices", "profile"), ("of_held", "holder")])
def test_lists_of_devices_are_for_the_owner_of_the_profile(rules, op, arg):
    assert rules[op] == Rule(roles=USERS, owning="profile", arg=arg)


@pytest.mark.parametrize("op", ["of_gateways", "month_total", "months", "online", "rf_by_profile", "rf_shown", "bonus",
                                "bonus_parse"])
def test_server_wide_reads_are_for_the_admin_through_any_entry(rules, op):
    assert rules[op] == Rule(roles=ADMINS), f"traffic.{op}: чтение открыто не только администратору"


def test_a_device_limit_is_set_from_the_chat_by_the_owner_not_the_holder(rules):
    """`owned`: держатель переданного устройства предел не ставит (он не владелец)."""
    assert rules["limit_device_put"] == Rule(roles=USERS, owning="owned", arg="device", via=CHAT, target="device")


def test_a_profile_limit_is_set_by_the_admin_from_the_chat(rules):
    assert rules["limit_profile_put"] == Rule(roles=ADMINS, arg="profile", via=CHAT, target="profile")


@pytest.mark.parametrize("op", ["handshakes", "live", "period_reset", "merge", "poll", "limits_tick", "month_reset",
                                "recheck", "deltas_apply", "month_replay", "period_replay", "rf_transit"])
def test_ticks_and_operations_for_modules_are_internal(rules, op):
    """Опрос, сброс месяца, слияние счётчиков с провода — счётчики правит чужая команда."""
    assert rules[op] == Rule(), f"traffic.{op} открыта с провода"


def test_the_profile_limit_tells_by_default():
    """Одно умолчание флага «говорить ли» во всей области — сказать (было «молчать»)."""
    assert inspect.signature(traffic_api.Api.limit_profile_put).parameters["notify"].default is True


def test_the_direct_month_reset_is_gone_into_force():
    names = {n for n, _ in inspect.getmembers(traffic_api.Api, inspect.isfunction)}
    assert "month_reset_direct" not in names
    assert inspect.signature(traffic_api.Api.month_reset).parameters["force"].default is False


def test_the_lifecycle_and_leaving_are_ports_not_operations():
    """`device_leaving`, `profile_leaving` — исполнение портов нижних, а не операции модуля."""
    assert not set(ops_of(traffic_api.Api, "traffic")) & {"device_born", "device_moved", "device_leaving",
                                                          "profile_leaving", "month_reset_direct", "owner_limit"}


def test_the_links_port_names_the_accounting_composition():
    methods = sorted(n for n, _ in inspect.getmembers(traffic_api.Links, inspect.isfunction) if not n.startswith("_"))
    assert methods == ["pair_peer4", "rf_links", "rf_on", "subnets"]


def test_the_replica_port_carries_the_four_counter_changes():
    methods = sorted(n for n, _ in inspect.getmembers(traffic_api.Replica, inspect.isfunction)
                     if not n.startswith("_"))
    assert methods == ["merged", "month_reset", "noted", "period_reset"]


# ── типы ─────────────────────────────────────────────────────────────────────

def test_online_list_records_carry_no_online_flag():
    """В перечне «на связи» записи только на связи: поля `online` у записи нет (одно правило — момент опроса)."""
    assert set(traffic_model.Online.__dataclass_fields__) == {"device", "profile", "last_handshake"}
    assert "online" in traffic_model.DeviceUsage.__dataclass_fields__


def test_the_answer_of_the_journal_replay_is_named_deltas_applied():
    assert hasattr(traffic_model, "DeltasApplied") and not hasattr(traffic_model, "Applied")


def test_a_device_without_counters_has_no_missing_count():
    """Счёта пропаж пиров в 5.0.0 нет: в ответах трафика устройства его не видно."""
    assert "missing_count" not in traffic_model.DeviceUsage.__dataclass_fields__


def test_the_rf_fault_is_a_code_with_the_host_text_not_a_phrase():
    assert set(traffic_model.RfShown.__dataclass_fields__) == {"enabled", "visible", "fault"}
    assert set(traffic_model.RfFaultCode.__args__) == {"read", "apply"}   # type: ignore[attr-defined]


@pytest.mark.parametrize("code", ["no_profile", "no_device", "admin_profile", "over_profile", "bonus"])
def test_the_refusal_codes_are_closed(code):
    assert code in traffic_model.Failed.__args__                           # type: ignore[attr-defined]


def test_there_are_no_other_refusal_codes():
    assert set(traffic_model.Failed.__args__) == {"no_profile", "no_device", "admin_profile", "over_profile",   # type: ignore[attr-defined]
                                                 "bonus"}


def test_the_bonus_text_is_at_most_32_signs_on_the_wire():
    codec = MethodCodec(traffic_api.Api.bonus_parse, owner="traffic")
    assert codec.decode_params({"text": "1" * 32})["text"] == "1" * 32
    with pytest.raises(ApiError):
        codec.decode_params({"text": "1" * 33})


def test_the_bonus_percent_is_bounded_by_100():
    with pytest.raises(ApiError):
        MethodCodec(traffic_api.Api.bonus_parse, owner="traffic").encode_result(traffic_model.Bonus("pct", pct=101))


# ── настройки ────────────────────────────────────────────────────────────────

def test_the_settings_and_their_defaults():
    by = {s.key: s.default for s in traffic_model.SETTINGS}
    assert by == {"limits.traffic_bonus_gb": 100, "limits.traffic_warn_percent": 80,
                  "notifications.client_events.over_limit": True, "notifications.client_events.bonus": True,
                  "app.online_handshake_seconds": 300, "app.scheduler.traffic_poll_minutes": 5,
                  "app.scheduler.monthly_reset_day": 1, "app.scheduler.monthly_reset_hour": 0}


def test_the_reset_day_stays_within_28():
    """День сброса 29–31 в феврале не наступил бы — месяц не сбросился бы вовсе."""
    lim = traffic_model.RESET_DAY.limits
    assert (lim.lo, lim.hi) == (1, 28)


# ── события ──────────────────────────────────────────────────────────────────

TRAFFIC_EVENTS = {"evt_traffic_quota_exceeded", "evt_traffic_quota_warning", "evt_traffic_bonus_granted",
                  "evt_traffic_month_reset", "evt_traffic_limit_changed"}


def test_the_traffic_events_belong_to_this_module():
    cat = shipped()
    owned = {n for n in cat.names() if cat.owner(n) == "agent.traffic"}
    assert owned == TRAFFIC_EVENTS, "у события трафика другой владелец или лишнее событие"


def test_the_profile_limit_word_is_its_own_record_for_the_owner():
    """Бывший вариант `traffic_limit` записи трёх модулей — своя запись трафика, адресат прежний."""
    cat = shipped()
    assert cat.audience("evt_traffic_limit_changed") == ("user",)
    assert set(cat.fields("evt_traffic_limit_changed")) == {"profile", "before", "after"}
    if cat.has("evt_profile_terms_changed"):
        assert "traffic_limit" not in cat.variants("evt_profile_terms_changed")


def test_the_exhaustion_variants():
    assert set(shipped().variants("evt_traffic_quota_exceeded")) == {"admin_device", "device", "handed_device",
                                                                     "admin_profile", "profile", "profile_no_bonus"}
