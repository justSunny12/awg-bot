"""Проверки настроек `app.client_config.dns1` / `dns2`: только адрес IPv4.

Цена ошибки: договор отдаёт оба адреса типом `Addr4` — принятый адрес IPv6 делает ответ `resolver.users()`
некодируемым, и чтение резолвера пользователей отказывает, пока адрес не вернут.
"""
from __future__ import annotations

import pytest

from awgbot.agent.resolver.model import DNS1, DNS2
from awgbot.agent.settings.model import ADDRESS, EMPTY
from awgbot.proto.errors import ApiError

from . import _make


def _checks(tmp_path):
    return _make.resolver_stand(tmp_path).built.setting_checks


@pytest.mark.parametrize("key", [DNS1.key, DNS2.key])
@pytest.mark.parametrize("bad", ["2001:db8::53", "::ffff:192.0.2.53", "fe80::1%eth0", "192.0.2.300", "dns.example.org"])
def test_an_address_other_than_ipv4_is_refused(tmp_path, key, bad):
    with pytest.raises(ApiError) as e:
        _checks(tmp_path)[key](bad)
    assert (e.value.name, e.value.data.get("why")) == ("invalid", ADDRESS)


@pytest.mark.parametrize("key", [DNS1.key, DNS2.key])
def test_an_ipv4_address_is_taken_as_is(tmp_path, key):
    assert _checks(tmp_path)[key]("192.0.2.53") == "192.0.2.53"


def test_the_first_is_required_and_the_second_may_be_empty(tmp_path):
    checks = _checks(tmp_path)
    assert checks[DNS2.key]("") == ""
    with pytest.raises(ApiError) as e:
        checks[DNS1.key]("")
    assert e.value.data.get("why") == EMPTY
