"""Самопроверка обвязки стенда области (`_make.py`): заглушки ключей, журнал исполнений, порт владения.

Цена ошибки: заглушка ключа не проходит кодек провода — тесты карантина падают по ошибке обвязки;
журнал исполнений `Dependents` теряет вызов — тест «все позваны в порядке слоёв» зелёный зря.
"""
from __future__ import annotations

import base64

from awgbot.agent.devices import api as devices_api
from awgbot.proto.codec import MethodCodec

from ._make import PSK, ProfilesOnly, dependents_journal, key


def test_dummy_keys_are_32_bytes_and_pass_the_wire():
    assert len(base64.b64decode(key(7))) == 32 and len(base64.b64decode(PSK)) == 32
    MethodCodec(devices_api.Api.quarantine, owner="devices").decode_params(
        {"public_key": key(1), "preshared_key": PSK, "address": "192.0.2.9", "iface": "awg0"})


def test_the_dependents_journal_records_every_fake_in_order():
    j, fakes = dependents_journal()
    for f in reversed(fakes):
        f.profile_leaving(3, "deleted", None)
    assert [n for n, _ in j.of("profile_leaving")] == ["routing.Dependents", "subscription.Dependents",
                                                       "traffic.Dependents", "blocks.Dependents",
                                                       "devices.Dependents"]
    assert j.of("profile_leaving")[0][1] == (3, "deleted", None)


def test_profiles_only_answers_by_the_owners_port():
    class Users:
        def of_participant(self, participant):
            from awgbot.agent.users.model import Owned
            return Owned(own=5, guest=None, name="Ann")

    o = ProfilesOnly(Users())
    assert o.profile_of(1) == (5, None, "Ann") and o.held(5) == [] and o.device_owners(9) == (None, None)
