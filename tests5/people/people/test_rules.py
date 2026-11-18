"""Договор people без исполнения: правила сценариев, состав, роли сборки, события, настройки.

Цена ошибки: пользователь заводит или удаляет профили; администратор удаляет профиль с терминала мимо
чата (действия области — из чата); первое устройство администратора не выдаётся установщиком, пока
администратора нет, или выдаётся гостевым экземпляром второго сервера; объявление уходит не тем.
"""
from __future__ import annotations

import inspect

import pytest

from awgbot.agent.access.model import ADMINS, CHAT, ON_HOST, USERS, Rule, table
from awgbot.agent.people import api as people_api
from awgbot.agent.people import model as people_model
from awgbot.proto.ops import kind_of, ops_of
from tests5.kit.events import shipped

OPS = {"create", "remove", "block", "unblock", "friend_device", "admin_bootstrap", "recipients"}


@pytest.fixture(scope="module")
def rules() -> dict[str, Rule]:
    return {k.split(".", 1)[1]: v for k, v in table({"people": people_api.Api}).items()}


def test_the_contract_has_exactly_the_seven_scenarios():
    ops = ops_of(people_api.Api, "people")
    assert set(ops) == OPS
    assert {n for n in ops if kind_of(ops[n]) == "read"} == {"recipients"}


def test_the_guest_instance_has_no_first_admin_device():
    assert set(people_api.SERVED["server"]) == OPS
    assert set(people_api.SERVED["guest"]) == OPS - {"admin_bootstrap"}, "гостевой экземпляр выдаёт первое устройство"
    assert people_api.SERVED["gateway"] == frozenset()


def test_create_is_for_the_admin_from_the_chat(rules):
    assert rules["create"] == Rule(roles=ADMINS, via=CHAT)


@pytest.mark.parametrize("op", ["remove", "block", "unblock"])
def test_profile_scenarios_are_for_the_admin_from_the_chat(rules, op):
    assert rules[op] == Rule(roles=ADMINS, arg="profile", via=CHAT, target="profile")


def test_the_friend_device_is_for_the_owner_from_the_chat(rules):
    assert rules["friend_device"] == Rule(roles=USERS, owning="profile", arg="profile", via=CHAT, target="profile")


def test_the_first_admin_device_is_open_to_the_terminal_before_the_admin(rules):
    """Терминал (установщик) — пока роли `admin` нет ни у кого; после — ролью; чат — администратору."""
    assert rules["admin_bootstrap"] == Rule(roles=ADMINS, via=ON_HOST, unclaimed=True)


def test_recipients_are_read_by_the_admin(rules):
    assert rules["recipients"] == Rule(roles=ADMINS)


def test_the_module_declares_no_ports_and_no_refusal_codes():
    """Сценарий отдаёт отказ шага как есть: своих кодов у модуля нет."""
    protocols = {n for n, v in vars(people_api).items() if inspect.isclass(v) and v.__module__ == people_api.__name__}
    assert protocols == {"Api"}
    assert not hasattr(people_model, "Failed") and not hasattr(people_model, "Denied")


def test_the_block_pause_days_allow_an_open_pause():
    from awgbot.proto.codec import MethodCodec
    codec = MethodCodec(people_api.Api.block, owner="people")
    assert codec.decode_params({"profile": 3, "reason": "admin_silent", "pause": 0})["pause"] == 0
    assert codec.decode_params({"profile": 3, "reason": "admin_silent"}).get("pause") is None


def test_the_activation_setting_tells_by_default():
    assert {s.key: s.default for s in people_model.SETTINGS} == {"notifications.client_events.activation": True}


def test_the_people_events_belong_to_this_module():
    cat = shipped()
    assert {n for n in cat.names() if cat.owner(n) == "agent.people"} == {"evt_profile_invite_activated",
                                                                          "evt_profile_guest_upgraded"}
    assert cat.audience("evt_profile_invite_activated") == ("admin",)
    assert set(cat.variants("evt_profile_invite_activated")) == {"plain", "guest_upgraded"}
    assert cat.audience("evt_profile_guest_upgraded") == ("user",)
    assert cat.fields("evt_profile_invite_activated")["account"] == "binding"
