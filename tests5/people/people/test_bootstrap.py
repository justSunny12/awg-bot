"""Первое устройство администратора (`people.admin_bootstrap`): терминал до назначения, чат после кода.

Цена ошибки: установщик без Telegram не может выдать первую конфигурацию; повтор в терминале плодит
устройства; после кода «первый» бот заводит второе первое устройство, хотя конфиг уже выдан в терминале;
пир не встал — а «выдано» осталось навсегда; при назначенном из чата администраторе терминал выдаёт ещё
одно; о выдаче уходит событие, которое некому показывать.
"""
from __future__ import annotations

import pytest

from awgbot.agent.kernel.host import HostRefused
from awgbot.proto.errors import ApiError


def _why(e):
    return e.value.name, e.value.data.get("why")


def test_the_terminal_gets_the_first_device_before_any_admin(bare):
    with bare.as_("cli:root"):
        got = bare.people.admin_bootstrap()
    assert got.device.profile == got.profile and got.device.name == ""
    assert bare.users.admin().id == got.profile
    assert bare.identity.admin() is not None and bare.identity.admin().chat is None, \
        "участник установки получил привязку чата"
    assert [k for m in ("people", "devices", "users") for k in bare.events(m).kinds()
            if k[0].startswith("evt_device")] == [], "о первом устройстве выпущено событие"


def test_a_terminal_repeat_gives_the_same_device(bare):
    with bare.as_("cli:root"):
        first = bare.people.admin_bootstrap()
        again = bare.people.admin_bootstrap()
    assert again.device.id == first.device.id and len(bare.wires.peers["awg0"]) == 1


def test_the_code_after_the_terminal_binds_the_same_profile_and_device(bare):
    with bare.as_("cli:root"):
        first = bare.people.admin_bootstrap()
        code = bare.identity.admin_code("first").code
    with bare.as_(1):
        bare.identity.claim(code, "", "")
        with pytest.raises(ApiError) as e:
            bare.people.admin_bootstrap()
    assert _why(e) == ("failed", "issued"), "после кода бот завёл второе первое устройство"
    assert bare.users.admin().id == first.profile and len(bare.devices.of_profile(first.profile)) == 1


def test_the_chat_admin_gets_it_once_after_the_code(bare):
    with bare.as_("cli:root"):
        code = bare.identity.admin_code("first").code
    with bare.as_(1):
        bare.identity.claim(code, "", "")
        got = bare.people.admin_bootstrap()
        with pytest.raises(ApiError) as e:
            bare.people.admin_bootstrap()
    assert got.device.profile == bare.users.admin().id
    assert _why(e) == ("failed", "issued")


def test_the_terminal_after_a_chat_admin_is_told_admin_exists(w):
    with w.as_("cli:root"), pytest.raises(ApiError) as e:
        w.people.admin_bootstrap()
    assert _why(e) == ("failed", "admin_exists")


def test_a_peer_that_did_not_come_up_lets_the_repeat_make_it_again(bare):
    bare.wires.refuse("put")
    with bare.as_("cli:root"), pytest.raises(HostRefused):
        bare.people.admin_bootstrap()
    assert bare.users.admin() is not None, "профиль администратора не остался после отказа пира"
    assert bare.devices.of_profile(bare.users.admin().id) == []
    bare.wires.heal("put")
    with bare.as_("cli:root"):
        got = bare.people.admin_bootstrap()
    assert got.device.profile == bare.users.admin().id
