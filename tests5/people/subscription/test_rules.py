"""Договор subscription без исполнения: правила операций, состав, роли сборки, типы, события, настройки.

Цена ошибки: держатель читает подписку владельца целиком (счёт приостановки, отсрочку) или пользователь —
чужую; пользователь продлевает себе срок или правит даты; администратор продлевает с терминала мимо чата;
начисление дней объявления, такт сроков или снятие приостановки кодом открываются с провода; подписка
попадает в сборку шлюза; событие подписки выпускает не тот модуль.
"""
from __future__ import annotations

import inspect

import pytest

from awgbot.agent.access.model import ADMINS, CHAT, HANDS, USERS, Rule, table
from awgbot.agent.subscription import api as sub_api
from awgbot.agent.subscription import model as sub_model
from awgbot.proto import events_load as el
from awgbot.proto.codec import MethodCodec
from awgbot.proto.errors import ApiError
from awgbot.proto.ops import kind_of, ops_of
from tests5.kit.events import shipped

OPS = {"get", "owner_terms", "list", "expiring", "days_plan", "credit_for", "extend_kinds", "kinds", "rules",
       "code_live", "extend", "dates_put", "days_add", "days_close", "grace_take", "pause", "resume_code", "resume",
       "start", "pause_admin", "resume_admin", "resume_by_code", "mail_codes", "recheck", "expiry_tick", "pause_tick"}
READS = {"get", "owner_terms", "list", "expiring", "days_plan", "credit_for", "extend_kinds", "kinds", "rules",
         "code_live"}


@pytest.fixture(scope="module")
def rules() -> dict[str, Rule]:
    return {k.split(".", 1)[1]: v for k, v in table({"subscription": sub_api.Api}).items()}


def test_the_contract_has_exactly_the_twenty_six_operations():
    ops = ops_of(sub_api.Api, "subscription")
    assert set(ops) == OPS
    assert {n for n in ops if kind_of(ops[n]) == "read"} == READS


def test_subscription_serves_the_server_but_not_the_gateway():
    assert set(sub_api.SERVED["server"]) == OPS
    assert sub_api.SERVED["gateway"] == frozenset()


def test_the_module_declares_no_ports():
    """Портов у подписки нет: всё нужное — операции нижних."""
    protocols = {n for n, v in vars(sub_api).items() if inspect.isclass(v) and v.__module__ == sub_api.__name__}
    assert protocols == {"Api"}


def test_get_is_for_the_own_profile_or_the_own_holder_profile(rules):
    assert rules["get"] == Rule(roles=HANDS, owning="self", arg="profile")


def test_the_holder_sees_only_the_owner_terms(rules):
    """Держателю о владельце — узкое чтение правилом `donor`: статус, конец, вид приостановки."""
    assert rules["owner_terms"] == Rule(roles=HANDS, owning="donor", arg="profile")
    assert set(sub_model.OwnerTerms.__dataclass_fields__) == {"profile", "status", "end", "pause"}


@pytest.mark.parametrize("op", ["list", "expiring", "days_plan", "credit_for", "extend_kinds", "kinds"])
def test_admin_reads_are_for_the_admin_through_any_entry(rules, op):
    assert rules[op] == Rule(roles=ADMINS)


def test_the_rules_of_the_installation_are_for_everyone_with_hands(rules):
    assert rules["rules"] == Rule(roles=HANDS)


@pytest.mark.parametrize("op", ["extend", "dates_put"])
def test_terms_are_changed_by_the_admin_from_the_chat(rules, op):
    assert rules[op] == Rule(roles=ADMINS, arg="profile", via=CHAT, target="profile")


@pytest.mark.parametrize("op", ["days_add", "days_close"])
def test_announcement_days_are_granted_by_the_admin_from_the_chat(rules, op):
    assert rules[op] == Rule(roles=ADMINS, via=CHAT)


@pytest.mark.parametrize("op", ["grace_take", "pause", "resume_code", "resume"])
def test_the_owner_acts_on_his_profile_from_the_chat(rules, op):
    """`profile`: держатель переданного устройства подпиской владельца не распоряжается."""
    assert rules[op] == Rule(roles=USERS, owning="profile", arg="profile", via=CHAT, target="profile")


@pytest.mark.parametrize("op", ["code_live", "start", "pause_admin", "resume_admin", "resume_by_code", "mail_codes",
                                "recheck", "expiry_tick", "pause_tick"])
def test_operations_for_modules_are_internal(rules, op):
    assert rules[op] == Rule(), f"subscription.{op} открыта с провода"


@pytest.mark.parametrize("op", ["extend", "dates_put", "resume"])
def test_the_only_flag_is_notify_and_it_tells_by_default(op):
    params = inspect.signature(getattr(sub_api.Api, op)).parameters
    assert params["notify"].default is True
    assert not set(params) & {"owner", "changed", "tell", "by", "plain"}, "флаги «кому» вернулись в подпись"


def test_resume_by_code_has_no_tell_flag_and_say_is_gone():
    assert list(inspect.signature(sub_api.Api.resume_by_code).parameters) == ["self", "code"]
    assert "say" not in set(ops_of(sub_api.Api, "subscription"))


def test_only_the_issue_of_the_resume_code_carries_a_secret():
    """Код выхода — секрет на один показ: его отдаёт только выпуск; заведение приостановки его не несёт, и
    повтор приостановки тем же ключом отдаёт ответ целиком."""
    assert MethodCodec(sub_api.Api.resume_code, owner="subscription").secret_result is True
    assert MethodCodec(sub_api.Api.pause, owner="subscription").secret_result is False
    assert set(sub_model.Paused.__dataclass_fields__) == {"reserved_days", "until"}


def test_profile_leaving_is_a_port_not_an_operation():
    assert "profile_leaving" not in set(ops_of(sub_api.Api, "subscription"))


# ── типы ─────────────────────────────────────────────────────────────────────

def test_the_open_pause_refusal_is_gone():
    """Продление на открытой приостановке администратора разрешено: кода `open_pause` нет."""
    assert "open_pause" not in sub_model.Failed.__args__                          # type: ignore[attr-defined]
    failed = set(sub_model.Failed.__args__)                                        # type: ignore[attr-defined]
    assert failed == {"no_profile", "kind", "unlimited", "forever", "debt", "no_offer", "no_pause", "not_paused"}
    assert set(sub_model.Denied.__args__) == {"admin_pause"}                       # type: ignore[attr-defined]


def test_the_pause_carries_the_frozen_remainder():
    assert set(sub_model.Pause.__dataclass_fields__) == {"mode", "since", "reserved_days", "until", "frozen_s"}


def test_the_subscription_answer_carries_what_the_screens_used_to_compute():
    fields = set(sub_model.Sub.__dataclass_fields__)
    assert {"status", "end_shown", "left_s", "warned", "can_pause", "can_resume", "grace", "pause"} <= fields


def test_the_period_kinds_and_their_minimal_lengths():
    assert set(sub_model.Kind.__args__) == {"day", "week", "month", "year", "never"}   # type: ignore[attr-defined]
    assert sub_model.KIND_MIN_DAYS == {"day": 1, "week": 7, "month": 28, "year": 365}


@pytest.mark.parametrize("days, ok", [(1, True), (3650, True), (0, False), (3651, False)])
def test_the_days_of_an_announcement_are_bounded(days, ok):
    codec = MethodCodec(sub_api.Api.days_add, owner="subscription")
    if ok:
        assert codec.decode_params({"profiles": [3], "days": days})["days"] == days
    else:
        with pytest.raises(ApiError):
            codec.decode_params({"profiles": [3], "days": days})


@pytest.mark.parametrize("days, ok", [(0, True), (3650, True), (-1, False), (3651, False)])
def test_the_admin_pause_days_allow_zero_for_an_open_one(days, ok):
    codec = MethodCodec(sub_api.Api.pause_admin, owner="subscription")
    if ok:
        assert codec.decode_params({"profile": 3, "days": days})["days"] == days
    else:
        with pytest.raises(ApiError):
            codec.decode_params({"profile": 3, "days": days})


@pytest.mark.parametrize("code, ok", [("DUMM", True), ("D" * 64, True), ("DUM", False), ("D" * 65, False)])
def test_the_resume_code_length(code, ok):
    codec = MethodCodec(sub_api.Api.resume_by_code, owner="subscription")
    if ok:
        assert codec.decode_params({"code": code})["code"] == code
    else:
        with pytest.raises(ApiError):
            codec.decode_params({"code": code})


# ── настройки ────────────────────────────────────────────────────────────────

def test_the_settings_and_their_defaults():
    by = {s.key: s.default for s in sub_model.SETTINGS}
    assert by == {"subscription.period_choices": ["day", "week", "month", "year", "never"],
                  "subscription.period_labels": {}, "subscription.notify_thresholds_minutes": STEPS,
                  "grace.grace_days": 14, "pause.pause_max_total_days": 28, "pause.monthly_pause_days": 2,
                  "email.resume_code_len": 8, "email.poll_interval_sec": 60,
                  "notifications.client_events.grace": True, "app.scheduler.expiry_check_minutes": 60}


STEPS = [(43200, "30 дней"), (20160, "14 дней"), (10080, "7 дней"), (1440, "1 день"), (120, "2 часа")]


def test_there_are_no_words_in_the_defaults():
    """Подписи периодов — значения, какими их записал человек: в коде умолчаний-слов нет."""
    assert sub_model.KIND_LABELS.default == {}


def test_the_thresholds_default_to_the_shipped_template():
    """Убранный из файла ключ не оставляет пользователей без предупреждений о конце: умолчание — шаблон поставки."""
    assert sub_model.THRESHOLDS.default == STEPS


# ── события ──────────────────────────────────────────────────────────────────

SUB_EVENTS = {"evt_subscription_expired", "evt_subscription_expires_soon", "evt_subscription_extended",
              "evt_subscription_paused", "evt_subscription_resumed", "evt_subscription_period_changed",
              "evt_subscription_grace_taken"}


def test_the_subscription_events_belong_to_this_module():
    cat = shipped()
    assert {n for n in cat.names() if cat.owner(n) == "agent.subscription"} == SUB_EVENTS


def test_the_period_word_is_its_own_record():
    cat = shipped()
    assert cat.audience("evt_subscription_period_changed") == ("user",)
    if cat.has("evt_profile_terms_changed"):
        assert "period" not in cat.variants("evt_profile_terms_changed")


def test_the_resume_variants_and_the_grace_word_to_the_admin():
    cat = shipped()
    assert set(cat.variants("evt_subscription_resumed")) == {"auto", "email_code", "by_admin", "by_owner"}
    assert cat.audience("evt_subscription_resumed", "by_owner") == ("holder",)
    assert cat.audience("evt_subscription_grace_taken") == ("admin",)
    assert set(cat.variants("evt_subscription_expires_soon")) == {"plain", "grace_offer"}


def test_the_grace_offer_carries_the_grace_and_the_subscription_buttons():
    """Под предложением отсрочки — сама отсрочка и экран подписки; простое предупреждение — свои кнопки записи."""
    record = el.catalog()["evt_subscription_expires_soon"]
    assert record.resolved("grace_offer").actions == ("do:grace", "open:subscription")
    assert record.resolved("plain").actions == ("open:subscription", "do:extend")
