"""Образ значений обвязки `route.host` с диска: лишний ключ (образ записал код другого выпуска) пропускается
строкой журнала раз на ключ; нехватка ключа и значение не по форме — по-прежнему «не по форме».

Цена ошибки: после отката между 5.x образ «не по форме» — файл окружения юнита закрепления не сверяется, и
после перезагрузки скрипт ставит правила по прежнему файлу; принятый за образ неполный — в файл root уходит
окружение без подсети.
"""
from __future__ import annotations

import logging

import pytest

from awgbot.core.route.hostenv import env_of

BODY = {"subnet": "10.8.1.0/24", "dns1": "10.8.1.1", "dns2": None, "admin_dns": "10.8.0.53", "iface": "awg0"}


def test_an_extra_key_is_skipped_and_told_once(caplog):
    body = {**BODY, "later_key": "x"}
    with caplog.at_level(logging.WARNING, logger="awgbot.core"):
        for _ in range(3):
            assert env_of(body) == env_of(BODY)
    told = [r for r in caplog.records if r.name == "awgbot.core" and "later_key" in r.getMessage()]
    assert len(told) == 1, f"строк журнала о лишнем ключе: {len(told)}"


@pytest.mark.parametrize("key", sorted(BODY))
def test_a_missing_key_is_still_not_in_form(key):
    body = {k: v for k, v in BODY.items() if k != key}
    with pytest.raises(ValueError):
        env_of({**body, "later_key": "x"})


def test_a_value_out_of_form_with_an_extra_key_is_still_not_in_form():
    with pytest.raises(ValueError):
        env_of({**BODY, "subnet": "10.8.1.1/24", "later_key": "x"})


@pytest.mark.parametrize("key", ["dns1", "dns2"])
def test_an_ipv6_dns_address_is_not_in_form(key):
    """Адреса DNS устройств — только IPv4, как у формы провода: IPv6 из образа на диске в файл root не идёт."""
    with pytest.raises(ValueError):
        env_of({**BODY, key: "2606:4700:4700::1111"})
