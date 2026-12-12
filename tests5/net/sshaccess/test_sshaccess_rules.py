"""Правила операций `sshaccess`, перечень того, что исполняет каждая роль, и события модуля в каталоге.

Цена ошибки: смена порта входа, открытая пользователю или ключу с провода, позволяет чужому человеку закрыть
администратору SSH; закрытая терминалу шлюза — администратор шлюза с неработающим ботом не может сменить порт.
"""
from __future__ import annotations

from typing import get_args

from awgbot.agent.access.model import ADMINS, ON_HOST
from awgbot.agent.sshaccess import api as sshaccess_api
from awgbot.agent.sshaccess import model as sshaccess_model
from tests5.kit.events import shipped
from tests5.net._rules import Want, problems

WANT = {
    "port": Want("read", ADMINS),
    "owner": Want("read", ADMINS),
    "port_busy": Want("read", ADMINS),
    "port_change": Want("act", ADMINS, ON_HOST),
}


def test_every_operation_has_the_rule_named_by_the_contract():
    assert problems("sshaccess", sshaccess_api.Api, WANT) == []


def test_server_and_gateway_serve_everything():
    every = frozenset(WANT)
    assert sshaccess_api.SERVED == {"server": every, "gateway": every}


def test_the_module_owns_exactly_its_three_events_and_the_followed_one_is_for_the_server_only():
    """У шлюза своя запись `evt_gateway_ssh_port_followed`: вариант шлюза в записи сервера дал бы два
    сообщения на одно расхождение."""
    cat = shipped()
    own = sorted(n for n in cat.names() if cat.owner(n) == "agent.sshaccess")
    assert own == ["evt_firewall_ssh_port_change", "evt_firewall_ssh_port_followed", "evt_firewall_ssh_port_locked"]
    assert cat.variants("evt_firewall_ssh_port_followed") == ("server",)
    assert cat.variants("evt_firewall_ssh_port_change") == ("done", "failed")


def test_the_port_fact_has_three_outcomes_and_unknown_is_not_stopped():
    """«Не удалось узнать» — отдельное слово, а не пустой список портов: иначе панель скажет «sshd не запущен»."""
    assert set(get_args(sshaccess_model.SshdSeen)) == {"listening", "stopped", "unknown"}
    assert sshaccess_model.PORT_CHANGE_S == 400
