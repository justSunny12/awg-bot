"""Известный почтовый провайдер по адресу (`notify.mail.provider`).

Цена ошибки: адрес с доменом в другом регистре не узнан, и администратор вводит серверы руками; незнакомый домен
получает чужие серверы; чтение открыто не администратору.
"""
from __future__ import annotations

import pytest

from awgbot.agent.access.model import ADMINS
from awgbot.agent.notify.mail import api as mail_api
from awgbot.agent.notify.mail.model import PROVIDERS, Provider
from tests5.net._rules import rules_of

from . import _make


@pytest.fixture
def st(tmp_path):
    stand = _make.mail_stand(tmp_path, net=_make.FakeNet(), egress=_make.Egress(ready=True))
    stand.act_as("telegram:100200300")
    return stand


def test_a_known_domain_names_the_provider_and_its_servers(st):
    got = st.api.provider("box@gmail.com")
    assert got == Provider(code="gmail", imap_host="imap.gmail.com", imap_port=993, smtp_host="smtp.gmail.com",
                           smtp_port=587)


@pytest.mark.parametrize("address", ["box@Gmail.COM", "BOX@GMAIL.COM", " box@gmail.com "])
def test_the_domain_is_matched_regardless_of_case(st, address):
    got = st.api.provider(address)
    assert got is not None and got.code == "gmail", "домен в другом регистре не узнан"


@pytest.mark.parametrize("address", ["box@example.org", "gmail.com", "@gmail.com", "box@mail.gmail.com"])
def test_an_unknown_domain_or_no_address_is_none(st, address):
    assert st.api.provider(address) is None


def test_every_provider_of_the_table_is_found_by_its_domain(st):
    for domain, provider in PROVIDERS.items():
        assert st.api.provider(f"box@{domain.upper()}") == provider


def test_the_read_is_open_to_admins_only():
    rule = rules_of("notify.mail", mail_api.Api)["notify.mail.provider"]
    assert rule.roles == ADMINS and not rule.anyone and not rule.unclaimed, "чтение открыто не администратору"
    assert "provider" in mail_api.SERVED["server"] and "provider" in mail_api.SERVED["gateway"]
